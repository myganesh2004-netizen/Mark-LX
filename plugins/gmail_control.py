"""
plugins/gmail_control.py — Fully functional Gmail and IMAP/SMTP email management plugin.

Supports reading inbox digests, drafting emails, and sending emails with R3 external send approval.
Compliant with Mark LVIII plugin specifications and threading rules.
"""
from __future__ import annotations

import email
import imaplib
import smtplib
import json
from email.message import EmailMessage
from email.header import decode_header

from core import gemini, secrets_manager, approval as core_approval
from plugins._lviii_helper import payload, json_result, approval
from config import get_config

PLUGIN = payload(
    "gmail_control",
    "Manage Gmail and IMAP/SMTP email: read inbox digests, draft emails, and send emails (R3 approval required for sending).",
    {
        "action": {"type": "STRING", "enum": ["digest", "draft", "send"], "description": "Action to perform"},
        "query": {"type": "STRING", "description": "Search query or IMAP search criteria (default: UNSEEN or ALL)"},
        "draft": {"type": "STRING", "description": "Instructions or content for drafting an email"},
        "to": {"type": "STRING", "description": "Recipient email address for sending or drafting"},
        "subject": {"type": "STRING", "description": "Email subject"},
        "body": {"type": "STRING", "description": "Email body content"}
    },
    ["action"]
)


def _get_email_credentials() -> dict:
    """Retrieve email server settings from configuration or secure store."""
    try:
        cfg = get_config()
        # Check config block first, then secrets manager
        email_cfg = cfg.get("email_config", {})
        
        user = email_cfg.get("user") or secrets_manager.get_secret("email_user") or ""
        password = email_cfg.get("password") or secrets_manager.get_secret("email_password") or ""
        imap_server = email_cfg.get("imap_server") or "imap.gmail.com"
        imap_port = int(email_cfg.get("imap_port") or 993)
        smtp_server = email_cfg.get("smtp_server") or "smtp.gmail.com"
        smtp_port = int(email_cfg.get("smtp_port") or 587)
        
        return {
            "user": user,
            "password": password,
            "imap_server": imap_server,
            "imap_port": imap_port,
            "smtp_server": smtp_server,
            "smtp_port": smtp_port,
        }
    except Exception:
        return {}


def _decode_mime_header(value: str) -> str:
    """Decode MIME encoded headers like Subject or From."""
    if not value:
        return ""
    try:
        decoded_parts = decode_header(value)
        result = []
        for part, encoding in decoded_parts:
            if isinstance(part, bytes):
                result.append(part.decode(encoding or "utf-8", errors="replace"))
            else:
                result.append(str(part))
        return "".join(result)
    except Exception:
        return str(value)


def _fetch_inbox_digest(query: str, limit: int = 10) -> list[dict]:
    """Connect to IMAP and fetch recent email summaries."""
    creds = _get_email_credentials()
    user = creds.get("user")
    password = creds.get("password")
    if not user or not password:
        raise RuntimeError("Email credentials are not configured. Provide 'email_user' and 'email_password' in secrets.")

    mail = imaplib.IMAP4_SSL(creds["imap_server"], creds["imap_port"])
    try:
        mail.login(user, password)
        mail.select("inbox")

        # Default to UNSEEN if no query provided
        search_criteria = query if query and query.strip() else "UNSEEN"
        try:
            status, messages = mail.search(None, search_criteria)
        except Exception:
            status, messages = mail.search(None, "ALL")

        if status != "OK":
            return []

        id_list = messages[0].split()
        # Take the most recent 'limit' emails
        latest_ids = id_list[-limit:]

        digest = []
        for msg_id in reversed(latest_ids):
            status, msg_data = mail.fetch(msg_id, "(RFC822)")
            if status != "OK":
                continue
                
            msg = email.message_from_bytes(msg_data[0][1])
            subject = _decode_mime_header(msg.get("Subject", ""))
            sender = _decode_mime_header(msg.get("From", ""))
            
            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        payload_bytes = part.get_payload(decode=True)
                        if payload_bytes:
                            body = payload_bytes.decode("utf-8", errors="replace")
                            break
            else:
                payload_bytes = msg.get_payload(decode=True)
                if payload_bytes:
                    body = payload_bytes.decode("utf-8", errors="replace")

            digest.append({
                "id": msg_id.decode("utf-8", errors="ignore"),
                "from": sender,
                "subject": subject,
                "date": msg.get("Date", ""),
                "snippet": body[:300].strip()
            })
        return digest
    finally:
        try:
            mail.close()
            mail.logout()
        except Exception:
            pass


def _send_email(to: str, subject: str, body: str) -> bool:
    """Send an email via SMTP."""
    creds = _get_email_credentials()
    if not creds.get("user") or not creds.get("password"):
        raise RuntimeError("SMTP credentials missing.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = creds["user"]
    msg["To"] = to
    msg.set_content(body)

    # Note: Using SMTP_SSL or starttls depending on port
    if creds["smtp_port"] == 465:
        with smtplib.SMTP_SSL(creds["smtp_server"], creds["smtp_port"]) as server:
            server.login(creds["user"], creds["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(creds["smtp_server"], creds["smtp_port"]) as server:
            server.starttls()
            server.login(creds["user"], creds["password"])
            server.send_message(msg)
    return True


def run(parameters: dict, player=None, session_memory=None) -> str:
    """Entry point for gmail_control plugin."""
    action = str(parameters.get("action", "digest")).strip().lower()
    
    try:
        if action == "digest":
            digest = _fetch_inbox_digest(parameters.get("query", ""))
            if not digest:
                return json_result("done", "gmail_control", count=0, message="No emails found.")
            
            # Create a summary for the assistant to speak
            summary_lines = []
            for d in digest[:5]:
                summary_lines.append(f"From: {d['from']}\nSubject: {d['subject']}\nSnippet: {d['snippet'][:100]}...")
            
            summary = "\n\n".join(summary_lines)
            if player:
                player.show_content("EMAIL DIGEST", summary)
                player.write_log(f"JARVIS: Fetched {len(digest)} emails.")
                
            return json_result("done", "gmail_control", count=len(digest), digest=digest)

        elif action == "draft":
            to = parameters.get("to", "")
            subject = parameters.get("subject", "Draft from Jarvis")
            body = parameters.get("body", "")
            
            # If a 'draft' instruction is provided but no body, use LLM to generate content
            instruction = parameters.get("draft")
            if instruction and not body:
                prompt = f"Write a professional email based on this instruction: {instruction}\nRecipient: {to}\nSubject: {subject}"
                res = gemini.text(prompt, tier=gemini.SMART)
                body = res if res else f"Draft regarding: {instruction}"
            
            draft_info = {"to": to, "subject": subject, "body": body}
            if player:
                player.show_content("EMAIL DRAFT", f"To: {to}\nSubject: {subject}\n\n{body}")
            
            return json_result("done", "gmail_control", draft=draft_info)

        elif action == "send":
            to = parameters.get("to")
            if not to:
                return json_result("failed", "gmail_control", reason="Recipient 'to' address is required for sending.")
            
            subject = parameters.get("subject", "Message from Jarvis")
            body = parameters.get("body", "")
            
            # R3 External Send Approval
            desc = f"Send email to {to} with subject '{subject}'"
            if not approval("gmail_control", core_approval.R3, desc, player):
                return json_result("failed", "gmail_control", reason="Approval denied for external send.")
            
            if _send_email(to, subject, body):
                msg = f"Email sent to {to} successfully."
                if player:
                    player.write_log(f"JARVIS: {msg}")
                return json_result("done", "gmail_control", sent=True, recipient=to)
            else:
                return json_result("failed", "gmail_control", reason="SMTP server accepted command but delivery failed.")

        return json_result("failed", "gmail_control", reason=f"Unknown action: {action}")
        
    except Exception as exc:
        err_msg = f"Gmail control error: {exc}"
        if player:
            player.write_log(f"ERR: {err_msg}")
        return json_result("failed", "gmail_control", reason=str(exc))
