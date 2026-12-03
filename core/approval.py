"""core/approval.py — Risk-tier approval policy, dry-run, and untrusted-origin flag.

Access tiers (risk classes):
  R0  read_only       — viewing data, no side-effects
  R1  reversible_write — changes that can be undone (edit, rename, copy)
  R2  destructive      — permanent deletes, overwrites, irreversible changes
  R3  external_send    — network calls, email, messages leaving this machine
  R4  system_admin     — registry, service, process, privilege escalation

Policy levels:
  PARANOID  ask for every R1+ action
  BALANCED  ask for R2+ (default)
  TRUSTED   ask for R3 and R4 only

Thread-safe; no Qt imports.
"""
from __future__ import annotations

import threading
from typing import Optional

# ── Risk class constants ──────────────────────────────────────────────────────
R0 = "read_only"
R1 = "reversible_write"
R2 = "destructive"
R3 = "external_send"
R4 = "system_admin"

_RISK_ORDER = [R0, R1, R2, R3, R4]


def _risk_index(risk_class: str) -> int:
    try:
        return _RISK_ORDER.index(risk_class)
    except ValueError:
        return 1  # unknown → treat as R1


# ── Policy levels ─────────────────────────────────────────────────────────────
class ApprovalPolicy:
    PARANOID = "PARANOID"   # ask R1+
    BALANCED = "BALANCED"   # ask R2+  (default)
    TRUSTED  = "TRUSTED"    # ask R3+

    # Minimum index (inclusive) that requires approval per level
    _THRESHOLDS = {
        PARANOID: 1,  # R1 and above
        BALANCED: 2,  # R2 and above
        TRUSTED:  3,  # R3 and above
    }

    @classmethod
    def threshold(cls, level: str) -> int:
        return cls._THRESHOLDS.get(level, cls._THRESHOLDS[cls.BALANCED])


# ── Module-level mutable state ────────────────────────────────────────────────
_state_lock = threading.RLock()

# Policy is loaded lazily from config on first access
_policy: Optional[str] = None
_always_allow: list[str] = []
_never_allow: list[str] = []

# Untrusted-origin flag: per-thread so web-fetch tasks don't cross-contaminate
_external_read_flag = threading.local()
_pending_lock = threading.RLock()
_pending: dict[str, dict] = {}


def queue_approval(tool_name: str, risk_class: str, description: str) -> str:
    import uuid
    request_id = uuid.uuid4().hex
    with _pending_lock:
        _pending[request_id] = {
            "id": request_id,
            "tool": tool_name,
            "tier": risk_class,
            "description": description,
            "status": "pending",
        }
    
    # Attempt mobile dispatch if the phone is connected
    try:
        from plugins import smartphone_access
        smartphone_access.dispatch_mobile_approval(tool_name, risk_class, description)
    except Exception:
        pass
        
    return request_id


def resolve_approval(request_id: str, approved: bool, approver: str = "hud") -> bool:
    with _pending_lock:
        item = _pending.get(request_id)
        if not item:
            return False
        item["status"] = "approved" if approved else "denied"
        item["approver"] = approver
    return approved


def pending_approvals() -> list[dict]:
    with _pending_lock:
        return [dict(v) for v in _pending.values() if v["status"] == "pending"]


def _load_policy_once() -> str:
    """Load from config on first call; cache afterwards."""
    global _policy
    if _policy is not None:
        return _policy
    try:
        from memory import config_manager
        _policy = config_manager.get_approval_policy()
    except Exception:
        _policy = ApprovalPolicy.BALANCED
    return _policy


# ── Policy getters/setters ────────────────────────────────────────────────────

def get_policy() -> str:
    with _state_lock:
        return _load_policy_once()


def set_policy(level: str) -> None:
    global _policy
    level = level.upper()
    if level not in (ApprovalPolicy.PARANOID, ApprovalPolicy.BALANCED,
                     ApprovalPolicy.TRUSTED):
        level = ApprovalPolicy.BALANCED
    with _state_lock:
        _policy = level
    try:
        from memory import config_manager
        config_manager.save_approval_policy(level)
    except Exception:
        pass


def add_always_allow(tool_name: str) -> None:
    with _state_lock:
        if tool_name not in _always_allow:
            _always_allow.append(tool_name)
        # Remove from never-allow if it was there
        if tool_name in _never_allow:
            _never_allow.remove(tool_name)


def add_never_allow(tool_name: str) -> None:
    with _state_lock:
        if tool_name not in _never_allow:
            _never_allow.append(tool_name)
        if tool_name in _always_allow:
            _always_allow.remove(tool_name)


def get_always_allow() -> list:
    with _state_lock:
        return list(_always_allow)


def get_never_allow() -> list:
    with _state_lock:
        return list(_never_allow)


# ── Untrusted-origin flag ─────────────────────────────────────────────────────

def set_external_read_active(active: bool) -> None:
    """Call when the model starts/stops reading web or external document content."""
    _external_read_flag.active = active


def is_external_read_active() -> bool:
    return getattr(_external_read_flag, "active", False)


# ── Core approval logic ───────────────────────────────────────────────────────

def requires_approval(risk_class: str, policy: Optional[str] = None) -> bool:
    """Return True if the given risk class needs user approval under *policy*.

    If *policy* is None the module-level policy is used.
    When an external read is active the effective risk class is raised by one
    level automatically (untrusted-origin rule).
    """
    try:
        if policy is None:
            policy = get_policy()
        policy = policy.upper()

        idx = _risk_index(risk_class)

        # Untrusted-origin: raise tier by one, capped at R4
        if is_external_read_active():
            idx = min(idx + 1, len(_RISK_ORDER) - 1)

        threshold = ApprovalPolicy.threshold(policy)
        return idx >= threshold
    except Exception:
        return True  # fail-safe: require approval when in doubt


def request_approval(
    tool_name: str,
    risk_class: str,
    description: str,
    player=None,
    force_prompt: bool = False,
) -> bool:
    """Ask the user to approve (or deny) a tool action.

    Returns True  → approved
            False → denied

    Resolution order:
      1. never_allow list → denied immediately.
      2. always_allow list → approved immediately unless force_prompt is set.
      3. If player is None (test/CLI) → approved (non-interactive default).
      4. policy is PARANOID without a player → denied.
      5. Otherwise log to HUD and return True (section 8 will wire the real button).
    """
    try:
        with _state_lock:
            if tool_name in _never_allow:
                return False
            if tool_name in _always_allow and not force_prompt:
                return True

        if player is None:
            # Never auto-approve a side-effecting action outside an interactive session.
            return False

        callback = getattr(player, "request_approval", None)
        if callable(callback):
            try:
                approved = bool(callback(tool_name, risk_class, description))
                if approved:
                    from core.audit import record
                    record(tool_name, {}, risk_class, "hud", "approved")
                return approved
            except Exception:
                return False

        request_id = queue_approval(tool_name, risk_class, description)
        try:
            player.write_log(
                f"⚠ APPROVAL REQUIRED: [{risk_class.upper()}] {tool_name} — {description} (id={request_id})"
            )
        except Exception:
            pass
        # Queue-based HUD/phone approvals are resolved later, not auto-approved.
        return False

    except Exception:
        return False  # fail-safe: deny on unexpected error


# ── Dry-run descriptions ──────────────────────────────────────────────────────

def dry_run_description(tool_name: str, args: dict) -> Optional[str]:
    """Return a human-readable preview of what *tool_name* would do, or None.

    New plugins register themselves here. Unknown tools return None.
    """
    try:
        _registry = _DRY_RUN_REGISTRY
        if tool_name in _registry:
            fn = _registry[tool_name]
            return fn(args)
        return None
    except Exception:
        return None


# Registry mapping tool_name -> callable(args) -> str
_DRY_RUN_REGISTRY: dict = {}


def register_dry_run(tool_name: str, fn) -> None:
    """Plugins call this to register their own dry-run description generator."""
    _DRY_RUN_REGISTRY[tool_name] = fn
