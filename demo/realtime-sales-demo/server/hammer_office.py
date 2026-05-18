"""Create Hammer Office accounts at https://office.hammer-corp.com/accounts/new.

Requires an authenticated Hammer staff session (HAMMER_OFFICE_EMAIL / HAMMER_OFFICE_PASSWORD).
Uses httpx + HTML form parsing by default; set HAMMER_OFFICE_USE_PLAYWRIGHT=1 for browser automation.
"""

from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

import httpx

from address_timezone import infer_hammer_timezone
from agreement_approvals import agreement_approval_status
from lead_zapier import normalize_phone_e164, split_name


class HammerOfficeError(RuntimeError):
    """Account creation failed or is not configured."""


@dataclass(frozen=True)
class HammerAccountRequest:
    email: str
    name: str = ""
    legal_name: str = ""
    display_name: str = ""
    phone: str = ""
    cell_phone: str = ""
    website: str = ""
    address: str = ""
    business_type: str = ""
    timezone: str = ""
    currency: str = ""
    gst_hst: str = ""
    qst: str = ""
    dealership_name: str = ""
    role: str = ""
    selected_plan: str = ""


@dataclass(frozen=True)
class HammerAccountResult:
    ok: bool
    message: str
    account_url: str | None = None
    dry_run: bool = False


def hammer_office_configured() -> bool:
    return bool(office_login_email() and office_login_password())


def office_base_url() -> str:
    return os.environ.get("HAMMER_OFFICE_BASE_URL", "https://office.hammer-corp.com").rstrip("/")


def office_login_email() -> str:
    return os.environ.get("HAMMER_OFFICE_EMAIL", "").strip()


def office_login_password() -> str:
    return os.environ.get("HAMMER_OFFICE_PASSWORD", "").strip()


def office_dry_run() -> bool:
    return os.environ.get("HAMMER_OFFICE_DRY_RUN", "").strip().lower() in ("1", "true", "yes")


def use_playwright() -> bool:
    return os.environ.get("HAMMER_OFFICE_USE_PLAYWRIGHT", "").strip().lower() in ("1", "true", "yes")


def playwright_headless() -> bool:
    """False opens a visible Chromium window (set HAMMER_OFFICE_HEADLESS=0 for local testing)."""
    return os.environ.get("HAMMER_OFFICE_HEADLESS", "1").strip().lower() not in ("0", "false", "no")


def playwright_slow_mo() -> int:
    """Milliseconds between Playwright actions — auto-enabled when the browser is visible."""
    raw = os.environ.get("HAMMER_OFFICE_SLOW_MO", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return 0 if playwright_headless() else 150


def playwright_keep_open_ms() -> int:
    """How long to leave the browser open after filling (visible mode only)."""
    if playwright_headless():
        return 0
    raw = os.environ.get("HAMMER_OFFICE_KEEP_OPEN", "").strip().lower()
    if raw in ("", "0", "false", "no"):
        return 0
    if raw in ("1", "true", "yes"):
        return 120_000
    try:
        return max(0, int(float(raw) * 1000))
    except ValueError:
        return 120_000


def display_name_already_taken(page_text: str) -> bool:
    """True when Hammer Office rejected submit because the public/display name exists."""
    t = " ".join(page_text.lower().split())
    if not t:
        return False
    taken_phrases = (
        "already been taken",
        "already taken",
        "has already been taken",
        "must be unique",
        "name is taken",
    )
    if any(p in t for p in taken_phrases):
        if "name" in t or "display" in t or "account[name]" in t:
            return True
    if "display name" in t and any(p in t for p in taken_phrases):
        return True
    return False


def uniquify_display_name(display: str) -> str:
    """Append three random digits to bypass duplicate public display names."""
    base = re.sub(r"\d{3}$", "", display.strip())
    if not base:
        base = "Dealership"
    return f"{base}{random.randint(100, 999)}"


def playwright_keep_browser_after_submit() -> bool:
    """
    When True (default for visible Chromium), do not close the browser after account
    creation so you can inspect errors on the page.
    Set HAMMER_OFFICE_KEEP_OPEN_AFTER_SUBMIT=0 to close immediately after submit.
    """
    if playwright_headless():
        return False
    raw = os.environ.get("HAMMER_OFFICE_KEEP_OPEN_AFTER_SUBMIT", "1").strip().lower()
    return raw not in ("0", "false", "no")


BUSINESS_TYPE_ALIASES: dict[str, str] = {
    "llc": "Limited Liability Corporation",
    "l.l.c": "Limited Liability Corporation",
    "limited liability company": "Limited Liability Corporation",
    "limited liability corporation": "Limited Liability Corporation",
    "sole proprietorship": "Sole Proprietorship",
    "sole prop": "Sole Proprietorship",
    "partnership": "Partnership",
    "corp": "Corporation",
    "corporation": "Corporation",
    "inc": "Corporation",
    "incorporated": "Corporation",
    "co-operative": "Co-operative",
    "cooperative": "Co-operative",
    "co-op": "Co-operative",
    "non-profit": "Non-profit Corporation",
    "nonprofit": "Non-profit Corporation",
    "non profit": "Non-profit Corporation",
}


def resolve_business_type_value(spoken: str) -> str:
    raw = spoken.strip()
    if not raw:
        return ""
    key = raw.lower().replace(".", "").strip()
    if key in BUSINESS_TYPE_ALIASES:
        return BUSINESS_TYPE_ALIASES[key]
    for alias, value in BUSINESS_TYPE_ALIASES.items():
        if alias in key or key in alias:
            return value
    for official in (
        "Sole Proprietorship",
        "Partnership",
        "Limited Liability Corporation",
        "Co-operative",
        "Non-profit Corporation",
        "Corporation",
    ):
        if official.lower() == key or key in official.lower():
            return official
    return raw


def require_agreement_approval(email: str) -> None:
    status = agreement_approval_status(email.strip())
    if not status.get("approved"):
        raise HammerOfficeError(
            "Agreement email not approved yet — visitor must reply I approve before account creation"
        )


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None
        self._in_form = False
        self._in_textarea = False
        self._textarea_name: str | None = None
        self._textarea_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        if tag == "form":
            self._in_form = True
            self._current = {
                "action": attr.get("action", ""),
                "method": (attr.get("method") or "get").lower(),
                "fields": {},
            }
            return
        if not self._in_form or self._current is None:
            return
        if tag == "input":
            name = attr.get("name")
            if not name:
                return
            input_type = (attr.get("type") or "text").lower()
            if input_type in ("submit", "button", "image"):
                return
            value = attr.get("value", "")
            if input_type in ("checkbox", "radio"):
                if attr.get("checked") is not None:
                    self._current["fields"][name] = value
            else:
                self._current["fields"][name] = value
        elif tag == "select":
            self._current["_select_name"] = attr.get("name", "")
            self._current["_select_options"] = []
        elif tag == "option" and "_select_options" in self._current:
            val = attr.get("value", "")
            label = ""
            self._current["_select_options"].append((val, label, attr.get("selected") is not None))
        elif tag == "textarea":
            self._in_textarea = True
            self._textarea_name = attr.get("name")
            self._textarea_chunks = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self._current is not None:
            select_name = self._current.pop("_select_name", None)
            options = self._current.pop("_select_options", None)
            if select_name and options:
                chosen = next((v for v, _, sel in options if sel), None)
                if chosen is None and options:
                    chosen = options[0][0]
                if chosen is not None:
                    self._current["fields"][select_name] = chosen
            self.forms.append(self._current)
            self._current = None
            self._in_form = False
        elif tag == "textarea" and self._in_textarea and self._textarea_name:
            self._current["fields"][self._textarea_name] = "".join(self._textarea_chunks)
            self._in_textarea = False
            self._textarea_name = None
            self._textarea_chunks = []
        elif tag == "select" and self._current is not None:
            select_name = self._current.pop("_select_name", None)
            options = self._current.pop("_select_options", [])
            if select_name and options:
                chosen = next((v for v, _, sel in options if sel), options[0][0])
                self._current["fields"][select_name] = chosen

    def handle_data(self, data: str) -> None:
        if self._in_textarea:
            self._textarea_chunks.append(data)


def parse_forms(html: str) -> list[dict[str, Any]]:
    parser = _FormParser()
    parser.feed(html)
    return parser.forms


def extract_csrf_token(html: str) -> str:
    match = re.search(
        r'<input[^>]+name="_csrf_token"[^>]+value="([^"]+)"',
        html,
        re.IGNORECASE,
    )
    if not match:
        match = re.search(
            r'<input[^>]+value="([^"]+)"[^>]+name="_csrf_token"',
            html,
            re.IGNORECASE,
        )
    if not match:
        raise HammerOfficeError("Could not find CSRF token on Hammer Office page")
    return match.group(1)


def _pick_account_form(forms: list[dict[str, Any]]) -> dict[str, Any] | None:
    for form in forms:
        action = str(form.get("action", "")).lower()
        fields = form.get("fields") or {}
        if "account" in action or any("account" in k for k in fields):
            return form
    for form in forms:
        fields = form.get("fields") or {}
        if any("email" in k.lower() for k in fields) and "user[password]" not in fields:
            return form
    return forms[0] if forms else None


def _field_key(name: str) -> str | None:
    n = name.lower()
    if "user[password]" in n or n.endswith("[password]") and "reset" not in n:
        return None
    if "csrf" in n:
        return None
    if "email" in n and "confirm" not in n:
        return "email"
    if "first" in n or n.endswith("[fname]"):
        return "first_name"
    if "last" in n or "lname" in n or "surname" in n:
        return "last_name"
    if "hubspot" in n:
        return None
    if "ein" in n or "tax_id" in n or "taxid" in n:
        return None
    if "legal" in n and "name" in n:
        return "legal_name"
    if "display" in n and "name" in n:
        return "display_name"
    if "mobile" in n or "cell" in n:
        return "cell_phone"
    if "phone" in n:
        return "phone"
    if "website" in n or "domain" in n or "url" in n:
        return "website"
    if "address" in n or "street" in n or "city" in n or "postal" in n or "zip" in n:
        return "address"
    if "timezone" in n or "time_zone" in n:
        return "timezone"
    if "currency" in n:
        return "currency"
    if "business_type" in n or "entity_type" in n or "company_type" in n:
        return "business_type"
    if "gst" in n or "hst" in n:
        return "gst_hst"
    if "qst" in n:
        return "qst"
    if any(x in n for x in ("dealership", "dealer_name", "company", "account_name", "store")):
        return "dealership_name"
    if "role" in n or "title" in n or "position" in n:
        return "role"
    if "plan" in n or "product" in n or "subscription" in n:
        return "selected_plan"
    if "name" in n and "user" not in n and "account" in n:
        return "dealership_name"
    return None


def apply_account_fields(form: dict[str, Any], req: HammerAccountRequest) -> dict[str, str]:
    fields: dict[str, str] = {k: str(v) for k, v in (form.get("fields") or {}).items()}
    first, last = split_name(req.name)
    phone = normalize_phone_e164(req.phone) if req.phone.strip() else ""
    cell = normalize_phone_e164(req.cell_phone) if req.cell_phone.strip() else phone
    website = req.website.strip()
    if website and not website.startswith(("http://", "https://")):
        website = f"https://{website}"

    legal = (req.legal_name or req.dealership_name or req.name).strip()
    display = (req.display_name or req.dealership_name or legal).strip()
    address = req.address.strip()
    timezone = req.timezone.strip() or infer_hammer_timezone(address)

    values: dict[str, str | None] = {
        "email": req.email.strip().lower(),
        "first_name": first,
        "last_name": last,
        "legal_name": legal,
        "display_name": display,
        "phone": phone,
        "cell_phone": cell,
        "website": website,
        "address": address,
        "business_type": req.business_type.strip(),
        "timezone": timezone,
        "currency": req.currency.strip(),
        "gst_hst": req.gst_hst.strip(),
        "qst": req.qst.strip(),
        "dealership_name": req.dealership_name.strip() or display,
        "role": req.role.strip(),
        "selected_plan": req.selected_plan.strip(),
    }

    for name, current in list(fields.items()):
        key = _field_key(name)
        if not key:
            continue
        val = values.get(key)
        if val:
            fields[name] = val

    # Hammer Office /accounts/new field names (verified on office.hammer-corp.com)
    owner = req.name.strip() or f"{first} {last}".strip()
    phone_display = req.phone.strip() or phone
    cell_display = req.cell_phone.strip() or cell
    explicit: dict[str, str | None] = {
        "account[email]": values["email"],
        "account[owner_name]": owner,
        "account[name]": values["display_name"],
        "account[legal_name]": values["legal_name"],
        "account[display_name]": values["display_name"],
        "account[phone_str]": phone_display,
        "account[mobile_str]": cell_display,
        "account[website_url]": website,
        "account[first_name]": values["first_name"],
        "account[last_name]": values["last_name"],
        "account[phone]": values["phone"],
        "account[website]": values["website"],
        "account[company]": values["dealership_name"],
        "account[role]": values["role"],
        "account[address]": values["address"],
        "account[business_type]": values["business_type"],
        "account[timezone]": values["timezone"],
        "account[currency]": values["currency"],
        "account[gst_hst]": values["gst_hst"],
        "account[qst]": values["qst"],
    }
    for name, val in explicit.items():
        if name in fields and val:
            fields[name] = val

    if not any(values["email"] and values["email"] in v for v in fields.values()):
        for name in fields:
            if _field_key(name) == "email" and values["email"]:
                fields[name] = values["email"]
                break

    return fields


def _login(client: httpx.Client, base: str) -> None:
    login_url = f"{base}/accounts/new"
    r = client.get(login_url)
    r.raise_for_status()
    csrf = extract_csrf_token(r.text)
    continue_url = f"{base}/accounts/new"
    resp = client.post(
        f"{base}/session",
        data={
            "_csrf_token": csrf,
            "user[email]": office_login_email(),
            "user[password]": office_login_password(),
            "continue": continue_url,
        },
    )
    resp.raise_for_status()
    if "Login to Hammer" in resp.text and "user[email]" in resp.text:
        raise HammerOfficeError("Hammer Office login failed — check HAMMER_OFFICE_EMAIL and HAMMER_OFFICE_PASSWORD")


def _submit_account_form(
    client: httpx.Client,
    base: str,
    html: str,
    req: HammerAccountRequest,
) -> HammerAccountResult:
    forms = parse_forms(html)
    form = _pick_account_form(forms)
    if not form:
        raise HammerOfficeError("No account form found at /accounts/new — is the staff user allowed to create accounts?")

    action = str(form.get("action") or "").strip() or "/accounts"
    method = str(form.get("method") or "post").lower()
    if method != "post":
        raise HammerOfficeError(f"Unexpected account form method: {method}")

    post_url = urljoin(f"{base}/accounts/new", action)
    fields = apply_account_fields(form, req)
    if office_dry_run():
        return HammerAccountResult(
            ok=True,
            message="dry run — form filled but not submitted",
            dry_run=True,
        )

    display_key = "account[name]"
    final_url = ""
    body = ""
    for _attempt in range(5):
        resp = client.post(post_url, data=fields)
        resp.raise_for_status()
        final_url = str(resp.url)
        body = resp.text
        if "/accounts/new" not in final_url or "Login to Hammer" in body:
            break
        if display_name_already_taken(body) and display_key in fields:
            fields[display_key] = uniquify_display_name(fields[display_key])
            if "account[display_name]" in fields:
                fields["account[display_name]"] = fields[display_key]
            continue
        break

    if "error" in body.lower() and "account" in body.lower() and "/accounts/new" in final_url:
        snippet = re.sub(r"\s+", " ", body)[:280]
        raise HammerOfficeError(f"Hammer Office rejected account creation: {snippet}")

    if "/accounts/new" in final_url and "Login to Hammer" not in body:
        raise HammerOfficeError("Account form may not have submitted — still on new account page")

    account_url = final_url if "/accounts/" in final_url else None
    return HammerAccountResult(
        ok=True,
        message="Hammer Office account created",
        account_url=account_url,
    )


def create_hammer_account(req: HammerAccountRequest, *, skip_approval_check: bool = False) -> HammerAccountResult:
    if not hammer_office_configured():
        raise HammerOfficeError(
            "Hammer Office automation is not configured — set HAMMER_OFFICE_EMAIL and HAMMER_OFFICE_PASSWORD"
        )

    email = req.email.strip().lower()
    if not email:
        raise HammerOfficeError("email is required")

    if not skip_approval_check:
        require_agreement_approval(email)

    if not req.dealership_name.strip() and not req.name.strip():
        raise HammerOfficeError("dealership_name or name is required")

    if use_playwright():
        from hammer_office_session import session_active, submit_hammer_account_form

        if session_active(email):
            return submit_hammer_account_form(email, req)
        return _create_with_playwright(req)

    base = office_base_url()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; HammerRealtimeSalesDemo/1.0; +https://www.hammer-corp.com)"
        ),
    }
    with httpx.Client(headers=headers, follow_redirects=True, timeout=45.0) as client:
        _login(client, base)
        page = client.get(f"{base}/accounts/new")
        page.raise_for_status()
        if "Login to Hammer" in page.text and "user[password]" in page.text:
            raise HammerOfficeError("Not authenticated after login — staff account may lack access")
        return _submit_account_form(client, base, page.text, req)


def _apply_display_name_on_page(page: Any, display: str, store: dict[str, str]) -> None:
    """Update Hammer public name fields (account[name]) after a duplicate-name rejection."""
    display = display.strip()
    if not display:
        return
    store["display_name"] = display
    playwright_fill_text(page, "account[name]", display, fast=True)
    if page.locator('input[name="account[display_name]"]:visible').count():
        playwright_fill_text(page, "account[display_name]", display, fast=True)


def _account_creation_form(page: Any) -> Any:
    """The new-account form (has account[email]), not the login form."""
    loc = page.locator('form:has(input[name="account[email]"])')
    if loc.count():
        return loc.first
    return page.locator("form").first


def _find_create_account_submit(page: Any) -> Any:
    """Locate the Create account submit control inside the account creation form."""
    form = _account_creation_form(page)
    scoped = [
        form.get_by_role("button", name=re.compile(r"create\s+account", re.I)),
        form.locator('input[type="submit"]'),
        form.locator('button[type="submit"]'),
        form.locator('button:has-text("Create account")'),
        form.locator('button:has-text("Create Account")'),
    ]
    for loc in scoped:
        try:
            if loc.count() > 0:
                return loc.first
        except Exception:
            continue
    # Page-wide fallbacks
    for loc in [
        page.get_by_role("button", name=re.compile(r"create\s+account", re.I)),
        page.locator('input[type="submit"][value*="Create"]'),
        page.locator('button:has-text("Create account")'),
    ]:
        try:
            if loc.count() > 0:
                return loc.first
        except Exception:
            continue
    return None


def _click_create_account_button(page: Any) -> None:
    """Click Create account using several strategies (Playwright sync API — same thread only)."""
    submit = _find_create_account_submit(page)
    form = _account_creation_form(page)

    if submit is not None:
        submit.scroll_into_view_if_needed()
        try:
            with page.expect_navigation(timeout=90_000, wait_until="domcontentloaded"):
                submit.click(force=True, timeout=15_000)
            return
        except Exception:
            pass
        try:
            submit.click(force=True, timeout=15_000)
            page.wait_for_load_state("domcontentloaded", timeout=90_000)
            return
        except Exception:
            pass

    # JavaScript: requestSubmit / submit on the account form
    clicked = page.evaluate(
        """() => {
          const email = document.querySelector('input[name="account[email]"]');
          const form = email ? email.closest('form') : null;
          if (!form) return false;
          const btn = form.querySelector('button[type="submit"], input[type="submit"]');
          if (btn) {
            btn.click();
            return true;
          }
          if (typeof form.requestSubmit === 'function') {
            form.requestSubmit();
            return true;
          }
          form.submit();
          return true;
        }"""
    )
    if clicked:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=90_000)
        except Exception:
            pass
        return

    raise HammerOfficeError(
        "Create account button not found on Hammer Office form — cannot submit"
    )


def playwright_submit_new_account(
    page: Any,
    store: dict[str, str],
    *,
    max_attempts: int = 5,
) -> str:
    """
    Click Create on /accounts/new; if still on the form because display name is taken,
    append three random digits and retry.
    """
    last_url = page.url
    for _ in range(max_attempts):
        _click_create_account_button(page)
        last_url = page.url
        if "/accounts/new" not in last_url:
            return last_url
        body = page.content()
        if not display_name_already_taken(body):
            break
        current = (store.get("display_name") or store.get("dealership_name") or "").strip()
        if not current and page.locator('input[name="account[name]"]').count():
            current = page.locator('input[name="account[name]"]').first.input_value().strip()
        new_display = uniquify_display_name(current)
        _apply_display_name_on_page(page, new_display, store)
    if "/accounts/new" in last_url:
        raise HammerOfficeError(
            "Account form may not have submitted — still on new account page "
            "(display name may still be taken after retries)"
        )
    return last_url


def playwright_fill_text(page: Any, field_name: str, value: str, *, fast: bool = False) -> None:
    if not value:
        return
    if field_name == "account[address]":
        playwright_fill_address(page, value, fast=fast)
        return
    loc = page.locator(
        f'input[name="{field_name}"]:visible, textarea[name="{field_name}"]:visible'
    )
    if not loc.count():
        return
    target = loc.first
    target.scroll_into_view_if_needed()
    if fast or playwright_headless():
        target.fill(value)
        return
    target.evaluate(
        "el => { el.style.outline = '3px solid #c91e1e'; el.style.outlineOffset = '2px'; }"
    )
    target.click()
    target.fill("")
    target.press_sequentially(value, delay=45)
    page.wait_for_timeout(350)
    target.evaluate("el => { el.style.outline = ''; el.style.outlineOffset = ''; }")


def playwright_fill_address(page: Any, value: str, *, fast: bool = False) -> None:
    """Fill account[address] — uses fill() (not slow typing) and verifies the value stuck."""
    addr = value.strip()
    if not addr:
        return
    loc = page.locator(
        '#account_address:visible, input[name="account[address]"]:visible'
    )
    if not loc.count():
        raise HammerOfficeError("Address field account[address] not found on Hammer Office form")
    target = loc.first
    target.scroll_into_view_if_needed()
    if not playwright_headless():
        target.evaluate(
            "el => { el.style.outline = '3px solid #c91e1e'; el.style.outlineOffset = '2px'; }"
        )
    target.click()
    target.fill(addr)
    target.evaluate(
        """el => {
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }"""
    )
    settle_ms = 50 if fast else 300
    page.wait_for_timeout(settle_ms)
    if not playwright_headless():
        target.evaluate("el => { el.style.outline = ''; el.style.outlineOffset = ''; }")
    current = target.input_value().strip()
    # Autocomplete widgets sometimes trim; require a substantial match
    probe = addr[: min(12, len(addr))].lower()
    if probe and probe not in current.lower():
        target.fill("")
        target.fill(addr)
        page.wait_for_timeout(50 if fast else 200)
        current = target.input_value().strip()
    if probe and probe not in current.lower():
        raise HammerOfficeError(
            f"Address did not stick in Hammer Office form (expected snippet {probe!r}, got {current!r})"
        )


def read_address_field(page: Any) -> str:
    loc = page.locator('#account_address, input[name="account[address]"]')
    if not loc.count():
        return ""
    return loc.first.input_value().strip()


def address_is_hammer_placeholder(address: str) -> bool:
    """True if address is empty or matches Hammer Office's example placeholder text."""
    a = " ".join(address.strip().lower().split())
    if not a:
        return True
    if a == "123 main street, seattle, wa 98134":
        return True
    return "123 main street" in a and "98134" in a


def playwright_clear_address(page: Any) -> None:
    """Clear address so nothing is pre-filled before the dealer provides their real address."""
    loc = page.locator('#account_address:visible, input[name="account[address]"]:visible')
    if not loc.count():
        return
    target = loc.first
    target.scroll_into_view_if_needed()
    target.click()
    target.fill("")
    target.evaluate(
        """el => {
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }"""
    )


def playwright_select_option(page: Any, field_name: str, spoken: str, *, resolved: str | None = None) -> None:
    loc = page.locator(f'select[name="{field_name}"]:visible')
    if not loc.count():
        raise HammerOfficeError(f"Dropdown not found: {field_name}")
    target = loc.first
    target.scroll_into_view_if_needed()
    value = resolved if resolved is not None else spoken
    if field_name == "account[business_type]":
        value = resolve_business_type_value(spoken)
    try:
        target.select_option(value=value)
        return
    except Exception:
        pass
    try:
        target.select_option(label=value)
        return
    except Exception:
        pass
    for opt in target.locator("option").all():
        opt_val = (opt.get_attribute("value") or "").strip()
        opt_label = opt.inner_text().strip()
        if not opt_val:
            continue
        combined = f"{opt_val} {opt_label}".lower()
        if value.lower() in combined or spoken.lower() in combined:
            target.select_option(value=opt_val)
            return
    raise HammerOfficeError(
        f"Could not select {field_name!r} — no matching option for {spoken!r} (tried {value!r})"
    )


def _create_with_playwright(req: HammerAccountRequest) -> HammerAccountResult:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise HammerOfficeError(
            "Playwright is not installed — pip install playwright && playwright install chromium"
        ) from exc

    base = office_base_url()
    owner = req.name.strip()
    phone_display = req.phone.strip()
    website = req.website.strip()
    if website and not website.startswith(("http://", "https://")):
        website = f"https://{website}"
    dealership = req.dealership_name.strip() or owner

    headless = playwright_headless()
    slow_mo = playwright_slow_mo()
    keep_open_ms = playwright_keep_open_ms()
    if not headless and keep_open_ms == 0:
        keep_open_ms = 120_000

    launch_opts: dict[str, Any] = {"headless": headless}
    if slow_mo > 0:
        launch_opts["slow_mo"] = slow_mo

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_opts)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.goto(f"{base}/accounts/new", wait_until="networkidle")
        if page.locator("#user_email").count():
            page.fill("#user_email", office_login_email())
            page.fill("#user_password", office_login_password())
            page.locator('form[action="/session"] button').click()
            page.wait_for_load_state("networkidle")

        if page.locator("#user_email").count():
            browser.close()
            raise HammerOfficeError("Playwright login to Hammer Office failed")

        display = (req.display_name or dealership).strip()
        legal = (req.legal_name or dealership).strip()
        playwright_fill_text(page, "account[email]", req.email.strip().lower())
        playwright_fill_text(page, "account[owner_name]", owner)
        playwright_fill_text(page, "account[name]", display)
        playwright_fill_text(page, "account[legal_name]", legal)
        playwright_fill_text(page, "account[phone_str]", phone_display)
        playwright_fill_text(page, "account[mobile_str]", req.cell_phone.strip() or phone_display)
        playwright_fill_text(page, "account[website_url]", website)
        if req.address.strip():
            playwright_fill_address(page, req.address.strip())
            tz = req.timezone.strip() or infer_hammer_timezone(req.address)
            if tz:
                try:
                    playwright_select_option(page, "account[timezone]", tz, resolved=tz)
                except HammerOfficeError:
                    pass
        if req.business_type.strip():
            playwright_select_option(page, "account[business_type]", req.business_type.strip())
        if req.currency.strip():
            playwright_select_option(page, "account[currency]", req.currency.strip())
        if req.gst_hst.strip():
            playwright_fill_text(page, "account[gst_hst_number]", req.gst_hst.strip())
        if req.qst.strip():
            playwright_fill_text(page, "account[qst_number]", req.qst.strip())
        if req.role.strip():
            playwright_fill_text(page, "account[role]", req.role.strip(), fast=True)

        if office_dry_run():
            if keep_open_ms > 0:
                page.wait_for_timeout(keep_open_ms)
            browser.close()
            return HammerAccountResult(ok=True, message="dry run — Playwright form filled", dry_run=True)

        url = playwright_submit_new_account(page, {"display_name": display})
        if keep_open_ms > 0:
            page.wait_for_timeout(keep_open_ms)
        browser.close()

    if "/accounts/new" in url:
        raise HammerOfficeError("Playwright may not have submitted the account form")
    return HammerAccountResult(
        ok=True,
        message="Hammer Office account created (Playwright)",
        account_url=url if "/accounts/" in url else None,
    )
