"""Persistent store for agreement-email \"I approve\" replies (Zapier Gmail → POST /api/zapier/approval)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

_SERVER_DIR = Path(__file__).resolve().parent
_DEFAULT_STORE = _SERVER_DIR / ".data" / "agreement_approvals.json"

_store_lock = Lock()


def _store_path() -> Path:
    override = os.environ.get("REALTIME_SALES_APPROVALS_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _DEFAULT_STORE


def normalize_email(email: str) -> str:
    return email.strip().lower()


def reply_indicates_approval(reply_text: str | None) -> bool:
    if not reply_text or not reply_text.strip():
        return False
    lowered = reply_text.lower()
    return bool(
        re.search(r"\bi\s+approve\b", lowered)
        or re.search(r"\bi\s+approved\b", lowered)
        or re.search(r"approved\s+the\s+terms", lowered)
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_store() -> dict[str, Any]:
    path = _store_path()
    if not path.is_file():
        return {"pending": {}, "approved": {}}
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else {}
    except (json.JSONDecodeError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("pending", {})
    data.setdefault("approved", {})
    if not isinstance(data["pending"], dict):
        data["pending"] = {}
    if not isinstance(data["approved"], dict):
        data["approved"] = {}
    return data


def _save_store(data: dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def register_pending_agreement(
    email: str,
    *,
    dealership: str = "",
    product_line: str = "",
    selected_plan: str = "",
) -> dict[str, str | bool]:
    """Called when agreement email is sent — voice agent waits for email reply."""
    key = normalize_email(email)
    entry: dict[str, str | bool] = {
        "email": key,
        "approved": False,
        "agreementSentAt": _utc_now(),
    }
    if dealership:
        entry["dealership"] = dealership
    if product_line:
        entry["productLine"] = product_line
    if selected_plan:
        entry["selectedPlan"] = selected_plan
    with _store_lock:
        data = _load_store()
        data["pending"][key] = entry
        data["approved"].pop(key, None)
        _save_store(data)
    return entry


def record_agreement_approval(
    email: str,
    *,
    approved: bool = True,
    reply_text: str | None = None,
    source: str = "zapier",
) -> dict[str, str | bool]:
    key = normalize_email(email)
    is_approved = bool(approved)
    if reply_text is not None:
        is_approved = reply_indicates_approval(reply_text)
    entry: dict[str, str | bool] = {
        "email": key,
        "approved": is_approved,
        "approvedAt": _utc_now(),
        "source": source,
    }
    if reply_text:
        entry["replyText"] = reply_text.strip()[:2000]
    with _store_lock:
        data = _load_store()
        pending = data["pending"].pop(key, None)
        if pending and isinstance(pending, dict):
            for field in ("dealership", "productLine", "selectedPlan", "agreementSentAt"):
                if field in pending and field not in entry:
                    entry[field] = pending[field]
        if is_approved:
            data["approved"][key] = entry
        else:
            data["pending"][key] = {**dict(pending or {}), **entry, "approved": False}
        _save_store(data)
    return entry


def agreement_approval_status(
    email: str,
    *,
    wait_seconds: int = 0,
    poll_interval_seconds: float = 3.0,
) -> dict[str, str | bool]:
    """Return approval state; optionally poll until wait_seconds elapses (Gmail→Zap lag)."""
    import time

    key = normalize_email(email)
    deadline = time.monotonic() + max(0, wait_seconds)
    while True:
        status = _approval_status_once(key)
        if status.get("approved") or wait_seconds <= 0:
            return status
        if time.monotonic() >= deadline:
            return status
        time.sleep(min(poll_interval_seconds, max(0.5, deadline - time.monotonic())))


def _approval_status_once(key: str) -> dict[str, str | bool]:
    with _store_lock:
        data = _load_store()
        approved_entry = data["approved"].get(key)
        pending_entry = data["pending"].get(key)
    if approved_entry and approved_entry.get("approved"):
        return {"approved": True, "email": key, **approved_entry}
    if pending_entry:
        return {"approved": False, "email": key, "pending": True, **pending_entry}
    return {"approved": False, "email": key, "pending": False}
