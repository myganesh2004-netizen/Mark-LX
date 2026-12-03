"""Authenticated, certificate-pinned local TLS command channel."""
from __future__ import annotations

import ipaddress
import base64
import json
import secrets
import socket
import ssl
import threading
import time
import uuid
from pathlib import Path


def _lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        value = sock.getsockname()[0]
        if _is_lan_address(value):
            return value
    except OSError:
        pass
    finally:
        sock.close()


def _is_lan_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
        return address.version == 4 and address.is_private and not address.is_loopback and not address.is_link_local
    except (ValueError, TypeError):
        return False


def _lan_addresses() -> list[str]:
    """Return usable private IPv4 addresses, preferring the active default route."""
    addresses: list[str] = []
    try:
        import psutil
        for name, entries in psutil.net_if_addrs().items():
            stats = psutil.net_if_stats().get(name)
            if stats is not None and not stats.isup:
                continue
            for entry in entries:
                if entry.family == socket.AF_INET and _is_lan_address(entry.address) and entry.address not in addresses:
                    addresses.append(entry.address)
    except Exception:
        pass
    preferred = _lan_ip()
    if preferred in addresses:
        addresses.remove(preferred)
    if _is_lan_address(preferred):
        addresses.insert(0, preferred)
    return addresses


def _server_identity() -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from datetime import datetime, timedelta, timezone

    root = Path(__file__).resolve().parent / "data"
    root.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = root / "server-cert.pem", root / "server-key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Phone Companion")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([
                *(x509.IPAddress(ipaddress.ip_address(value)) for value in (_lan_addresses() or ["127.0.0.1"])),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
            ]), critical=False)
            .sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    try:
        key_path.chmod(0o600)
    except OSError:
        pass
    return cert_path, key_path


class PhoneConnection:
    def __init__(self, port: int = 47831, token: str | None = None):
        if not 1024 <= port <= 65535:
            raise ValueError("Port must be between 1024 and 65535")
        self.port = port
        self.token = token or secrets.token_urlsafe(24)
        self._server: socket.socket | None = None
        self._client: ssl.SSLSocket | None = None
        self._send_lock = threading.Lock()
        self._pending: dict[str, dict] = {}
        self._pending_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_seen = 0.0
        self._device = "Android companion"
        self._device_status: dict | None = None
        self._pairing_text = ""
        self._pairing_qr_payload = ""
        self._last_error = ""
        self._screen_frame_handler = None
        self._last_screen_frame: bytes | None = None
        self._screen_frame_lock = threading.Lock()
        self._audio_frame_handler = None

    def set_screen_frame_handler(self, handler) -> None:
        """Install a best-effort callback for frames arriving from the phone."""
        self._screen_frame_handler = handler

    def latest_screen_frame(self) -> bytes | None:
        with self._screen_frame_lock:
            return self._last_screen_frame

    def set_audio_frame_handler(self, handler) -> None:
        """Install a best-effort callback for explicitly enabled phone mic audio."""
        self._audio_frame_handler = handler

    def _audit(self, event: str, **fields) -> None:
        try:
            path = Path(__file__).resolve().parent / "data" / "audit.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"time": int(time.time()), "event": event, **fields}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def connected(self) -> bool:
        return self._client is not None and time.monotonic() - self._last_seen < 60

    def start(self) -> str:
        cert_path, key_path = _server_identity()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(cert_path), str(key_path))
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Bind all interfaces to avoid selecting a VPN/virtual NIC by mistake.
        # _accept_loop rejects non-private peers before TLS authentication.
        server.bind(("0.0.0.0", self.port))
        server.listen(1)
        server.settimeout(1.0)
        self._server = server
        self._context = context
        self._thread = threading.Thread(target=self._accept_loop, name="phone-access", daemon=True)
        self._thread.start()
        # Fingerprint is computed over DER, not the PEM text.
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        fingerprint = cert.fingerprint(hashes.SHA256()).hex()
        addresses = _lan_addresses()
        address_text = "\n".join(f"Computer address: {value}" for value in addresses) or "Computer address: No private LAN address found"
        self._pairing_text = (f"{address_text}\nPort: {self.port}\n"
                              f"Pairing token (saved until disconnect): {self.token}\nCertificate SHA-256: {fingerprint}\n"
                              "On the phone, enter these details once and tap Connect. "
            "Use the address on the same Wi-Fi/LAN as the phone. Keep this token private. "
            "Only private-network peers are accepted over authenticated TLS.")
        if addresses:
            self._pairing_qr_payload = json.dumps({
                "type": "jarvis_phone_pair",
                "version": 1,
                "host": addresses[0],
                "port": self.port,
                "token": self.token,
                "fingerprint": fingerprint,
            }, separators=(",", ":"))
        return self._pairing_text

    def pairing_details(self) -> str:
        return self._pairing_text

    def pairing_qr_payload(self) -> str:
        """Return the first active LAN address and credentials for the phone QR."""
        return self._pairing_qr_payload

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                raw, addr = self._server.accept()
                if not addr or not _is_lan_address(addr[0]):
                    self._audit("rejected_non_private_peer")
                    raw.close()
                    continue
                raw.settimeout(15)
                client = self._context.wrap_socket(raw, server_side=True)
                client.settimeout(90)
                self._serve_client(client)
            except (OSError, ssl.SSLError) as exc:
                if not self._stop.is_set():
                    self._last_error = str(exc)[:240] or type(exc).__name__
                    continue

    def _read(self, reader) -> dict:
        raw = reader.readline(2_097_153)
        if not raw:
            raise ConnectionError("Phone disconnected")
        if len(raw) > 2_097_152 or not raw.endswith(b"\n"):
            raise ValueError("Protocol frame too large")
        value = json.loads(raw[:-1].decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Invalid protocol frame")
        return value

    def _send(self, client, payload: dict) -> None:
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._send_lock:
            client.sendall(encoded)

    def _serve_client(self, client) -> None:
        try:
            with client.makefile("rb") as reader:
                hello = self._read(reader)
                if hello.get("type") != "authenticate" or not secrets.compare_digest(str(hello.get("token", "")), self.token):
                    self._send(client, {"type": "error", "error": "authentication_failed"})
                    client.close()
                    return
                self._client = client
                self._last_error = ""
                self._device = str(hello.get("device", "Android companion"))[:80]
                self._last_seen = time.monotonic()
                self._device_status = None
                self._audit("connected", device=self._device)
                self._send(client, {"type": "authenticated", "protocol": 1})
                self._send(client, {"type": "sync_request", "protocol": 1})
                while not self._stop.is_set():
                    frame = self._read(reader)
                    self._last_seen = time.monotonic()
                    if frame.get("type") == "heartbeat":
                        self._device = str(frame.get("device", self._device))[:80]
                        self._send(client, {"type": "heartbeat_ack"})
                    elif frame.get("type") == "device_sync":
                        status = frame.get("status")
                        if isinstance(status, dict):
                            allowed = {
                                "model", "android_version", "battery_percent", "notification_access",
                                "contacts_permission", "screen_control_enabled", "all_shared_files_access",
                                "busy_mode", "default_dialer_role",
                            }
                            self._device_status = {key: status[key] for key in allowed if key in status}
                            self._audit("device_synchronized", device=self._device,
                                        fields=sorted(self._device_status))
                            self._send(client, {"type": "sync_ack", "protocol": 1})
                        else:
                            self._send(client, {"type": "sync_error", "error": "invalid_device_status"})
                    elif frame.get("type") == "response":
                        command_id = str(frame.get("id", ""))
                        with self._pending_lock:
                            waiter = self._pending.get(command_id)
                        if waiter:
                            waiter["response"] = frame
                            waiter["event"].set()
                    elif frame.get("type") == "screen_frame":
                        encoded = frame.get("data", "")
                        if isinstance(encoded, str) and len(encoded) <= 1_500_000:
                            try:
                                image = base64.b64decode(encoded, validate=True)
                                if len(image) > 1_100_000:
                                    continue
                                with self._screen_frame_lock:
                                    self._last_screen_frame = image
                                handler = self._screen_frame_handler
                                if handler and len(image) <= 1_100_000:
                                    handler(image)
                            except (ValueError, TypeError):
                                self._audit("invalid_screen_frame")
                    elif frame.get("type") == "screen_stopped":
                        with self._screen_frame_lock:
                            self._last_screen_frame = None
                    elif frame.get("type") == "audio_frame":
                        encoded = frame.get("data", "")
                        if isinstance(encoded, str) and len(encoded) <= 300_000:
                            try:
                                audio = base64.b64decode(encoded, validate=True)
                                handler = self._audio_frame_handler
                                if handler and len(audio) <= 220_000:
                                    handler(audio)
                            except (ValueError, TypeError):
                                self._audit("invalid_phone_audio_frame")
                    elif frame.get("type") == "audio_stopped":
                        handler = self._audio_frame_handler
                        if handler:
                            try: handler(None)
                            except Exception: pass
        except Exception as exc:
            self._last_error = str(exc)[:240] or type(exc).__name__
            self._audit("connection_error", error=self._last_error)
        finally:
            with self._screen_frame_lock:
                self._last_screen_frame = None
            if self._client is client:
                self._client = None
                self._device_status = None
                self._audit("disconnected", device=self._device)
            try:
                client.close()
            except OSError:
                pass

    def command(self, action: str, params: dict) -> str:
        client = self._client
        if not client or not self.connected:
            return "The phone companion is disconnected."
        command_id = str(uuid.uuid4())
        waiter = {"event": threading.Event(), "response": None}
        with self._pending_lock:
            self._pending[command_id] = waiter
        try:
            self._send(client, {"type": "command", "id": command_id, "action": action,
                                "params": params, "expires_at": int(time.time()) + 30,
                                "required_permissions": []})
            if not waiter["event"].wait(20):
                self._audit("command_timeout", command_id=command_id, action=action)
                return "The phone did not respond before the command timed out."
            result = waiter["response"] or {}
            self._audit("command", command_id=command_id, action=action,
                        status=result.get("status", "unknown"))
            return str(result.get("result") or result.get("error") or "Phone command completed.")
        except (OSError, ssl.SSLError) as exc:
            return f"Phone connection interrupted: {exc}"
        finally:
            with self._pending_lock:
                self._pending.pop(command_id, None)

    def status_text(self) -> str:
        if self.connected:
            if self._device_status is not None:
                return f"Phone connected locally: {self._device}. Device status synchronized."
            return f"Phone connected securely: {self._device}. Initial device synchronization is pending."
        if self._last_error:
            return f"Phone pairing is active, but the link is not connected: {self._last_error}"
        return "Pairing is active, but the phone is not connected."

    def stop(self) -> None:
        self._stop.set()
        self._audit("server_stopped")
        if self._client:
            try:
                self._client.shutdown(socket.SHUT_RDWR)
                self._client.close()
            except OSError:
                pass
        if self._server:
            try:
                self._server.close()
            except OSError:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
