"""Persistent Playwright session for incremental Hammer Office account form filling."""

from __future__ import annotations

import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from address_timezone import address_billing_context, infer_billing_currency_from_address, infer_hammer_timezone
from agreement_approvals import agreement_approval_status
from hammer_office import (
    HammerAccountRequest,
    HammerAccountResult,
    HammerOfficeError,
    hammer_office_configured,
    office_base_url,
    office_dry_run,
    office_login_email,
    office_login_password,
    playwright_clear_address,
    playwright_fill_address,
    playwright_fill_text,
    playwright_headless,
    playwright_submit_new_account,
    playwright_keep_browser_after_submit,
    playwright_keep_open_ms,
    playwright_select_option,
    playwright_slow_mo,
    read_address_field,
    require_agreement_approval,
    use_playwright,
)

# Aliases the voice agent may use → canonical field key
FIELD_ALIASES: dict[str, str] = {
    "full_address": "address",
    "business_address": "address",
    "street_address": "address",
    "mailing_address": "address",
    "full_business_address": "address",
    "business_phone": "phone",
    "primary_phone": "phone",
    "cell": "cell_phone",
    "mobile_phone": "cell_phone",
    "url": "website",
    "site": "website",
    "entity_type": "business_type",
    "company_type": "business_type",
}


def normalize_field_key(field: str) -> str:
    key = field.strip().lower().replace(" ", "_").replace("-", "_")
    return FIELD_ALIASES.get(key, key)


# Voice tool field name → Hammer Office input name
FIELD_TO_FORM: dict[str, str] = {
    "email": "account[email]",
    "name": "account[owner_name]",
    "owner_name": "account[owner_name]",
    "legal_name": "account[legal_name]",
    "display_name": "account[name]",
    "dealership_name": "account[name]",
    "phone": "account[phone_str]",
    "cell_phone": "account[mobile_str]",
    "mobile": "account[mobile_str]",
    "website": "account[website_url]",
    "address": "account[address]",
    "business_type": "account[business_type]",
    "currency": "account[currency]",
    "timezone": "account[timezone]",
    "gst_hst": "account[gst_hst_number]",
    "qst": "account[qst_number]",
    "role": "account[role]",
    "title": "account[role]",
    "position": "account[role]",
}

# Collected incrementally via fill_hammer_account_field; auto-submit when all are set.
_SUBMIT_REQUIRED_KEYS: tuple[str, ...] = (
    "email",
    "dealership_name",
    "name",
    "business_type",
    "phone",
    "website",
    "address",
    "currency",
    "role",
)


@dataclass
class _LiveSession:
    email: str
    browser: Any | None = None
    page: Any | None = None
    playwright: Any | None = None
    values: dict[str, str] = field(default_factory=dict)
    opened_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    submitted: bool = False
    account_url: str | None = None
    applied_fields: set[str] = field(default_factory=set)
    ready: threading.Event = field(default_factory=threading.Event)
    opening: bool = False
    pending_fills: list[tuple[str, str]] = field(default_factory=list)
    open_error: str | None = None
    submit_in_progress: bool = False


_manager_lock = threading.Lock()
_sessions: dict[str, _LiveSession] = {}
_submitted_accounts: dict[str, str | None] = {}
# Playwright sync API: browser/page must be used from ONE worker thread only.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hammer-office")
_log = logging.getLogger(__name__)

# All session keys written to the live form immediately before Create account is clicked.
_SYNC_TO_PAGE_KEYS: tuple[str, ...] = (
    "email",
    "name",
    "legal_name",
    "display_name",
    "dealership_name",
    "phone",
    "website",
    "address",
    "business_type",
    "currency",
    "timezone",
    "role",
    "gst_hst",
    "qst",
)


def _instant_mode() -> bool:
    return os.environ.get("HAMMER_OFFICE_INSTANT", "1").strip().lower() not in ("0", "false", "no")


def _norm_email(email: str) -> str:
    return email.strip().lower()


def _normalize_website(value: str) -> str:
    website = value.strip()
    if website and not website.startswith(("http://", "https://")):
        return f"https://{website}"
    return website


def _launch_browser(playwright: Any) -> tuple[Any, Any]:
    headless = playwright_headless()
    launch_opts: dict[str, Any] = {"headless": headless}
    slow_mo = playwright_slow_mo()
    if slow_mo > 0:
        launch_opts["slow_mo"] = slow_mo
    browser = playwright.chromium.launch(**launch_opts)
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    return browser, page


def _login_page(page: Any, base: str) -> None:
    page.goto(f"{base}/accounts/new", wait_until="domcontentloaded", timeout=45000)
    if not page.locator("#user_email").count():
        return
    page.fill("#user_email", office_login_email())
    page.fill("#user_password", office_login_password())
    page.locator('form[action="/session"] button').click()
    page.wait_for_load_state("domcontentloaded", timeout=45000)
    if page.locator("#user_email").count():
        raise HammerOfficeError("Playwright login to Hammer Office failed")


def _missing_for_submit(values: dict[str, str]) -> list[str]:
    missing: list[str] = []
    for key in _SUBMIT_REQUIRED_KEYS:
        if not (values.get(key) or "").strip():
            missing.append(key)
    return missing


def _merge_request_into_session(sess: _LiveSession, req: HammerAccountRequest) -> None:
    """Ensure backup create_hammer_account payload is in session before submit."""
    pairs: list[tuple[str, str]] = [
        ("email", req.email),
        ("name", req.name),
        ("legal_name", req.legal_name or req.dealership_name),
        ("display_name", req.display_name or req.dealership_name),
        ("dealership_name", req.dealership_name),
        ("phone", req.phone),
        ("cell_phone", req.cell_phone or req.phone),
        ("website", req.website),
        ("address", req.address),
        ("business_type", req.business_type),
        ("currency", req.currency),
        ("role", req.role),
        ("gst_hst", req.gst_hst),
        ("qst", req.qst),
    ]
    for key, val in pairs:
        if val and str(val).strip():
            _optimistic_store(sess, key, str(val).strip())


def _request_from_session(values: dict[str, str]) -> HammerAccountRequest:
    dealership = (values.get("dealership_name") or values.get("legal_name") or "").strip()
    phone = (values.get("phone") or values.get("cell_phone") or "").strip()
    return HammerAccountRequest(
        email=values.get("email", "").strip().lower(),
        name=values.get("name", "").strip(),
        legal_name=(values.get("legal_name") or dealership).strip(),
        display_name=(values.get("display_name") or dealership).strip(),
        phone=phone,
        cell_phone=(values.get("cell_phone") or phone).strip(),
        website=values.get("website", "").strip(),
        address=values.get("address", "").strip(),
        business_type=values.get("business_type", "").strip(),
        timezone=values.get("timezone", "").strip(),
        currency=values.get("currency", "").strip(),
        gst_hst=values.get("gst_hst", "").strip(),
        qst=values.get("qst", "").strip(),
        dealership_name=dealership,
        role=values.get("role", "").strip(),
        selected_plan=values.get("selected_plan", "").strip(),
    )


def _prefilled_from_values(values: dict[str, str]) -> list[str]:
    labels: list[str] = []
    if values.get("email"):
        labels.append("email")
    if values.get("dealership_name") or values.get("legal_name"):
        labels.extend(["display_name", "legal_name"])
    if values.get("name"):
        labels.append("name")
    return labels


def _seed_open_values(
    sess: _LiveSession,
    email: str,
    dealership_name: str,
    display_name: str,
    name: str,
) -> list[str]:
    """Store PHASE A fields in session immediately (instant mode — before browser is ready)."""
    if email.strip():
        _optimistic_store(sess, "email", email)
    dn = (dealership_name or display_name).strip()
    if dn:
        _optimistic_store(sess, "display_name", dn)
    if name.strip():
        _optimistic_store(sess, "name", name)
    return _prefilled_from_values(sess.values)


def _optimistic_store(sess: _LiveSession, key: str, value: str) -> None:
    """Update session values without Playwright (instant voice tool response)."""
    val = value.strip()
    if not val:
        return
    if key == "website":
        val = _normalize_website(val)
    if key == "email":
        val = val.lower()
    store = sess.values
    if key in ("phone", "cell_phone"):
        store["phone"] = val
        store["cell_phone"] = val
        return
    store[key] = val
    if key in ("display_name", "legal_name", "dealership_name"):
        store["dealership_name"] = val
        store["legal_name"] = val
        store["display_name"] = val
    if key == "address":
        tz = infer_hammer_timezone(val)
        if tz:
            store["timezone"] = tz
        currency = infer_billing_currency_from_address(val)
        if currency:
            store["currency"] = currency
        ctx = address_billing_context(val)
        if ctx.get("country"):
            store["billing_country"] = str(ctx["country"])


def _instant_fill_response(sess: _LiveSession, field: str, key: str, value: str) -> dict[str, str | bool]:
    missing = _missing_for_submit(sess.values)
    out: dict[str, str | bool] = {"ok": True, "field": field, "message": "ok"}
    if key == "address":
        ctx = address_billing_context(value)
        if sess.values.get("timezone"):
            out["timezone_set"] = str(sess.values["timezone"])
        if sess.values.get("currency"):
            out["currency_set"] = str(sess.values["currency"])
        country = ctx.get("country")
        if country:
            out["billing_country"] = str(country)
            out["region_code"] = str(ctx.get("region_code") or "")
            out["is_quebec"] = bool(ctx.get("is_quebec"))
            out["tax_field"] = str(ctx.get("tax_field") or "none")
            tax_prompt = str(ctx.get("tax_prompt") or "")
            parts = [f"ok — {country}", f"currency {sess.values.get('currency', '')}".strip()]
            if out.get("timezone_set"):
                parts.append(str(out["timezone_set"]))
            if tax_prompt:
                parts.append(tax_prompt)
            out["message"] = " — ".join(p for p in parts if p)
        else:
            out["message"] = "ok — confirm US or Canada"
    elif missing:
        out["message"] = f"ok — still need: {', '.join(missing)}"
    else:
        out["ready_to_submit"] = True
    return out


def _open_worker(
    key: str,
    email: str,
    dealership_name: str,
    display_name: str,
    name: str,
    *,
    require_approval: bool,
) -> None:
    try:
        if require_approval:
            require_agreement_approval(email)
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        browser, page = _launch_browser(pw)
        base = office_base_url()
        _login_page(page, base)
        playwright_clear_address(page)
        with _manager_lock:
            sess = _sessions.get(key)
            if not sess:
                browser.close()
                pw.stop()
                return
            sess.browser = browser
            sess.page = page
            sess.playwright = pw
            pending = list(sess.pending_fills)
            sess.pending_fills.clear()
        if email.strip():
            _apply_field_to_page(page, "email", email, sess.values, applied=sess.applied_fields)
        dn = (dealership_name or display_name).strip()
        if dn:
            _apply_field_to_page(page, "display_name", dn, sess.values, applied=sess.applied_fields)
            _apply_field_to_page(page, "legal_name", dn, sess.values, applied=sess.applied_fields)
            sess.values["dealership_name"] = dn
        if name.strip():
            _apply_field_to_page(page, "name", name, sess.values, applied=sess.applied_fields)
        for fld, val in pending:
            _apply_field_to_page(page, fld, val, sess.values, applied=sess.applied_fields, force=True)
        with _manager_lock:
            sess.opening = False
        sess.ready.set()
        if not _missing_for_submit(sess.values) and not sess.submitted:
            try:
                _maybe_submit_complete_session(email, sess)
            except Exception:
                pass
    except Exception as exc:
        with _manager_lock:
            sess = _sessions.get(key)
            if sess:
                sess.open_error = str(exc)
                sess.opening = False
        if sess:
            sess.ready.set()


def _background_fill(email: str, field: str, value: str) -> None:
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)
    if not sess or not sess.ready.wait(timeout=120):
        return
    if sess.open_error or not sess.page:
        return
    try:
        _apply_field_to_page(
            sess.page, field, value, sess.values, applied=sess.applied_fields, force=True
        )
        _maybe_submit_complete_session(email, sess)
    except Exception:
        _log.exception("background_fill failed for %s field %s", email, field)


def _maybe_submit_complete_session(email: str, sess: _LiveSession) -> None:
    """If all required fields are in session, sync form and click Create (Playwright thread)."""
    with _manager_lock:
        if sess.submitted or sess.submit_in_progress:
            return
        missing = _missing_for_submit(sess.values)
        if missing:
            return
        sess.submit_in_progress = True
    try:
        req = _request_from_session(sess.values)
        _sync_session_values_to_page(sess, req)
        result = submit_hammer_account_form(email, req)
        if not result.ok:
            raise HammerOfficeError(result.message or "submit failed")
    except Exception as exc:
        _log.exception("auto-submit failed for %s: %s", email, exc)
        with _manager_lock:
            sess.submit_in_progress = False
        raise
    finally:
        with _manager_lock:
            live = _sessions.get(_norm_email(email))
            if live:
                live.submit_in_progress = False


def _sync_session_values_to_page(sess: _LiveSession, req: HammerAccountRequest) -> None:
    """Push every collected value onto the live Hammer form before clicking Create."""
    if not sess.page:
        return
    for key in _SYNC_TO_PAGE_KEYS:
        val = _session_value_for_key(req, key, sess.values)
        if not val:
            continue
        try:
            _apply_field_to_page(
                sess.page,
                key,
                val,
                sess.values,
                applied=sess.applied_fields,
                force=True,
            )
        except HammerOfficeError as exc:
            _log.warning("sync field %s to page: %s", key, exc)


def _fill_then_submit_worker(email: str, field: str, value: str) -> dict[str, str | bool]:
    """
    Runs on the Playwright worker thread: apply last field, sync form, click Create account.
    """
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)
    if not sess:
        raise HammerOfficeError("No Hammer Office session")
    if not sess.ready.wait(timeout=120) or sess.open_error or not sess.page:
        raise HammerOfficeError("Hammer Office browser not ready")
    _apply_field_to_page(
        sess.page, field, value, sess.values, applied=sess.applied_fields, force=True
    )
    missing = _missing_for_submit(sess.values)
    if missing:
        raise HammerOfficeError(f"Cannot submit — still missing: {', '.join(missing)}")
    req = _request_from_session(sess.values)
    _sync_session_values_to_page(sess, req)
    still = _missing_for_submit(sess.values)
    if still:
        raise HammerOfficeError(f"Cannot submit — still missing after sync: {', '.join(still)}")
    result = submit_hammer_account_form(email, req)
    if not result.ok or result.dry_run:
        raise HammerOfficeError(result.message or "Account submit failed")
    return {
        "account_created": True,
        "account_url": result.account_url,
        "message": "account created — PHASE C now",
    }


def _background_fill_then_submit(email: str, field: str, value: str) -> None:
    """Queue fill+submit on the Playwright thread (legacy — prefer _fill_then_submit_worker)."""
    try:
        _fill_then_submit_worker(email, field, value)
    except Exception as exc:
        _log.exception("fill_then_submit failed for %s: %s", email, exc)


def _background_submit(email: str) -> None:
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)
        if not sess or sess.submitted or sess.submit_in_progress:
            return
    if not sess.ready.wait(timeout=120) or sess.open_error or not sess.page:
        _log.warning("background submit aborted: session not ready for %s", email)
        return
    try:
        _maybe_submit_complete_session(email, sess)
    except Exception as exc:
        _log.exception("background submit failed for %s: %s", email, exc)


def _try_auto_submit(sess: _LiveSession) -> HammerAccountResult | None:
    if sess.submitted:
        return HammerAccountResult(
            ok=True,
            message="Hammer Office account already created",
            account_url=sess.account_url,
        )
    if _missing_for_submit(sess.values):
        return None
    req = _request_from_session(sess.values)
    return submit_hammer_account_form(sess.email, req)


def _session_value_for_key(req: HammerAccountRequest, key: str, values: dict[str, str]) -> str:
    dealership = (values.get("dealership_name") or req.dealership_name or req.legal_name or "").strip()
    phone = (values.get("phone") or req.phone or req.cell_phone or "").strip()
    mapping: dict[str, str] = {
        "email": req.email.strip().lower(),
        "dealership_name": dealership,
        "name": (values.get("name") or req.name).strip(),
        "legal_name": (values.get("legal_name") or req.legal_name or dealership).strip(),
        "display_name": (values.get("display_name") or req.display_name or dealership).strip(),
        "business_type": (values.get("business_type") or req.business_type).strip(),
        "phone": phone,
        "cell_phone": (values.get("cell_phone") or req.cell_phone or phone).strip(),
        "website": (values.get("website") or req.website).strip(),
        "address": (values.get("address") or req.address).strip(),
        "currency": (values.get("currency") or req.currency).strip(),
        "timezone": (values.get("timezone") or req.timezone).strip(),
        "gst_hst": (values.get("gst_hst") or req.gst_hst).strip(),
        "qst": (values.get("qst") or req.qst).strip(),
        "role": (values.get("role") or req.role).strip(),
    }
    return mapping.get(key, "").strip()


def _apply_field_to_page(
    page: Any,
    field: str,
    value: str,
    store: dict[str, str],
    *,
    applied: set[str] | None = None,
    force: bool = False,
) -> None:
    key = normalize_field_key(field)
    if key not in FIELD_TO_FORM:
        raise HammerOfficeError(f"Unknown field {field!r} — use: {', '.join(sorted(FIELD_TO_FORM))}")
    form_name = FIELD_TO_FORM[key]
    val = value.strip()
    if not val:
        return

    if key == "website":
        val = _normalize_website(val)
    if key in ("email",):
        val = val.lower()

    if not force and applied is not None and key in applied and store.get(key) == val:
        return

    store[key] = val

    if key in ("phone", "cell_phone"):
        if not force and applied is not None and "phone" in applied and store.get("phone") == val:
            return
        playwright_fill_text(page, "account[phone_str]", val, fast=True)
        playwright_fill_text(page, "account[mobile_str]", val, fast=True)
        store["phone"] = val
        store["cell_phone"] = val
        if applied is not None:
            applied.add("phone")
            applied.add("cell_phone")
        return

    if form_name.endswith("[business_type]") or form_name.endswith("[currency]") or form_name.endswith(
        "[timezone]"
    ):
        playwright_select_option(page, form_name, val)
    else:
        playwright_fill_text(page, form_name, val, fast=True)

    if applied is not None:
        applied.add(key)

    if key == "address":
        tz = infer_hammer_timezone(val)
        if tz:
            store["timezone"] = tz
            try:
                playwright_select_option(page, "account[timezone]", tz, resolved=tz)
            except HammerOfficeError:
                pass
            if applied is not None:
                applied.add("timezone")
        currency = infer_billing_currency_from_address(val)
        if currency:
            store["currency"] = currency
            try:
                playwright_select_option(page, "account[currency]", currency, resolved=currency)
            except HammerOfficeError:
                pass
            if applied is not None:
                applied.add("currency")
        ctx = address_billing_context(val)
        if ctx.get("country"):
            store["billing_country"] = str(ctx["country"])


def _close_session(email: str, *, keep_open_ms: int | None = None) -> None:
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.pop(key, None)
    if not sess:
        return
    wait_ms = keep_open_ms if keep_open_ms is not None else playwright_keep_open_ms()
    try:
        if wait_ms > 0 and sess.page:
            sess.page.wait_for_timeout(wait_ms)
    finally:
        if sess.browser:
            try:
                sess.browser.close()
            except Exception:
                pass
        if sess.playwright:
            try:
                sess.playwright.stop()
            except Exception:
                pass


def prewarm_hammer_account_form(
    email: str,
    *,
    dealership_name: str = "",
    display_name: str = "",
    name: str = "",
) -> dict[str, str | bool]:
    """Open Hammer Office in the background before I approve (no approval check)."""
    if not hammer_office_configured() or not use_playwright():
        return {"ok": False, "message": "Hammer Office not configured"}
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)
        if sess and (sess.ready.is_set() or sess.opening):
            return {"ok": True, "message": "already prewarming or ready"}
    sess = _LiveSession(email=key, opening=True)
    prefilled = _seed_open_values(sess, email, dealership_name, display_name, name)
    with _manager_lock:
        _sessions[key] = sess
    _executor.submit(
        _open_worker,
        key,
        email.strip(),
        dealership_name.strip(),
        display_name.strip(),
        name.strip(),
        require_approval=False,
    )
    return {"ok": True, "message": "prewarming", "prefilled": prefilled}


def open_hammer_account_form(
    email: str,
    *,
    dealership_name: str = "",
    display_name: str = "",
    name: str = "",
) -> dict[str, str | bool]:
    if not hammer_office_configured():
        raise HammerOfficeError("Hammer Office is not configured")
    if not use_playwright():
        raise HammerOfficeError("Incremental form fill requires HAMMER_OFFICE_USE_PLAYWRIGHT=1")
    require_agreement_approval(email)

    key = _norm_email(email)
    if _instant_mode():
        with _manager_lock:
            sess = _sessions.get(key)
            if sess and sess.ready.is_set() and not sess.open_error:
                prefilled = _seed_open_values(sess, email, dealership_name, display_name, name)
                return {
                    "ok": True,
                    "browser_open": True,
                    "prefilled": prefilled,
                    "message": "form ready — ask next field now",
                }
            if sess and sess.opening:
                prefilled = _seed_open_values(sess, email, dealership_name, display_name, name)
                return {
                    "ok": True,
                    "browser_open": True,
                    "prefilled": prefilled,
                    "message": "form opening — ask next field now",
                }
            if sess:
                _close_session(email)
        sess = _LiveSession(email=key, opening=True)
        prefilled = _seed_open_values(sess, email, dealership_name, display_name, name)
        with _manager_lock:
            _sessions[key] = sess
        _executor.submit(
            _open_worker,
            key,
            email.strip(),
            dealership_name.strip(),
            display_name.strip(),
            name.strip(),
            require_approval=True,
        )
        return {
            "ok": True,
            "browser_open": True,
            "prefilled": prefilled,
            "message": "form ready — ask next field now",
        }

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise HammerOfficeError("Playwright is not installed") from exc

    pw = sync_playwright().start()
    browser, page = _launch_browser(pw)
    base = office_base_url()
    _login_page(page, base)
    playwright_clear_address(page)

    sess = _LiveSession(email=key, browser=browser, page=page, playwright=pw)
    sess.ready.set()
    with _manager_lock:
        _sessions[key] = sess

    filled: list[str] = []
    if email.strip():
        _apply_field_to_page(page, "email", email, sess.values, applied=sess.applied_fields)
        filled.append("email")
    if dealership_name.strip():
        dn = dealership_name.strip()
        _apply_field_to_page(page, "display_name", dn, sess.values, applied=sess.applied_fields)
        _apply_field_to_page(page, "legal_name", dn, sess.values, applied=sess.applied_fields)
        sess.values["dealership_name"] = dn
        filled.extend(["display_name", "legal_name"])
    if name.strip():
        _apply_field_to_page(page, "name", name, sess.values, applied=sess.applied_fields)
        filled.append("name")

    return {
        "ok": True,
        "browser_open": True,
        "prefilled": filled,
        "message": "Hammer Office form open — call fill_hammer_account_field after each answer",
    }


def fill_hammer_account_field(email: str, field: str, value: str) -> dict[str, str | bool]:
    if not hammer_office_configured():
        raise HammerOfficeError("Hammer Office is not configured")
    key = normalize_field_key(field)
    if key == "address":
        from hammer_office import address_is_hammer_placeholder

        if address_is_hammer_placeholder(value):
            raise HammerOfficeError(
                "address looks like the form placeholder — ask the dealer for their real street address"
            )
    norm_email = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(norm_email)
    if not sess:
        raise HammerOfficeError(
            "No open Hammer Office form for this email — call open_hammer_account_form first"
        )

    if _instant_mode():
        with _manager_lock:
            if sess.submitted:
                return {
                    "ok": True,
                    "field": field,
                    "account_created": True,
                    "account_url": sess.account_url,
                    "message": "account already created — PHASE C only",
                }
            _optimistic_store(sess, key, value)
            if not sess.ready.is_set():
                sess.pending_fills.append((field, value))
            ready = sess.ready.is_set()
        out = _instant_fill_response(sess, field, key, value)
        if out.get("ready_to_submit"):
            try:
                worker_out = _executor.submit(
                    _fill_then_submit_worker, norm_email, field, value
                ).result(timeout=180)
                out.update(worker_out)
                if not out.get("account_created"):
                    _executor.submit(_background_submit, norm_email)
            except Exception as exc:
                _log.exception("sync submit failed for %s", norm_email)
                out["account_created"] = False
                out.pop("ready_to_submit", None)
                out["message"] = f"submit failed — retrying: {exc}"[:200]
                _executor.submit(_background_submit, norm_email)
        elif ready:
            _executor.submit(_background_fill, norm_email, field, value)
        return out

    if not sess.page:
        raise HammerOfficeError("Hammer Office form is still opening — try again in a moment")
    _apply_field_to_page(sess.page, field, value, sess.values, applied=sess.applied_fields)
    key = normalize_field_key(field)

    auto = _try_auto_submit(sess)
    if auto is not None:
        return {
            "ok": True,
            "field": field,
            "account_created": True,
            "account_url": auto.account_url,
            "dry_run": auto.dry_run,
            "message": "account created — PHASE C.1 only: ask if Welcome to Hammer email arrived; wait before activate/password/card",
        }

    return _instant_fill_response(sess, field, key, value)


def submit_hammer_account_form(
    email: str,
    req: HammerAccountRequest | None = None,
) -> HammerAccountResult:
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)

    if not sess and req is None:
        raise HammerOfficeError("No open form — open_hammer_account_form or pass full account payload")

    if sess and sess.submitted:
        return HammerAccountResult(
            ok=True,
            message="Hammer Office account already created",
            account_url=sess.account_url,
        )

    if req is None and sess:
        req = _request_from_session(sess.values)

    if req and sess:
        _merge_request_into_session(sess, req)

    if not sess:
        if req:
            from hammer_office import create_hammer_account

            return create_hammer_account(req)
        raise HammerOfficeError("Session lost — reopen form")

    if not sess.page:
        if not sess.ready.wait(timeout=120):
            raise HammerOfficeError("Hammer Office browser session is not ready — reopen the form")
        if not sess.page:
            raise HammerOfficeError("Hammer Office browser session lost — reopen the form")

    if req:
        _sync_session_values_to_page(sess, req)

    page = sess.page
    addr = sess.values.get("address", "").strip()
    if addr and "address" not in sess.applied_fields:
        on_form = read_address_field(page)
        probe = addr[: min(12, len(addr))].lower()
        if not on_form or (probe and probe not in on_form.lower()):
            _apply_field_to_page(
                sess.page,
                "address",
                addr,
                sess.values,
                applied=sess.applied_fields,
                force=True,
            )
    still_missing = _missing_for_submit(sess.values)
    if still_missing:
        raise HammerOfficeError(
            f"Cannot submit yet — still missing: {', '.join(still_missing)}"
        )

    if office_dry_run():
        _close_session(email)
        return HammerAccountResult(ok=True, message="dry run — form filled, not submitted", dry_run=True)

    url = playwright_submit_new_account(page, sess.values)
    account_url = url if "/accounts/" in url else None
    with _manager_lock:
        live = _sessions.get(key)
        if live:
            live.submitted = True
            live.account_url = account_url
        _submitted_accounts[key] = account_url
    if playwright_keep_browser_after_submit():
        return HammerAccountResult(
            ok=True,
            message="Hammer Office account created — browser left open for review",
            account_url=account_url,
        )
    keep_ms = playwright_keep_open_ms()
    _close_session(email, keep_open_ms=keep_ms)
    return HammerAccountResult(
        ok=True,
        message="Hammer Office account created",
        account_url=account_url,
    )


def session_active(email: str) -> bool:
    return _norm_email(email) in _sessions


def account_already_created(email: str) -> tuple[bool, str | None]:
    key = _norm_email(email)
    with _manager_lock:
        sess = _sessions.get(key)
        if sess and sess.submitted:
            return True, sess.account_url
        if key in _submitted_accounts:
            return True, _submitted_accounts[key]
    return False, None
