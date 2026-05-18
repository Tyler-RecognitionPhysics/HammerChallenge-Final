"""Tests for Hammer Office account form helpers."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agreement_approvals import record_agreement_approval, register_pending_agreement
from hammer_office import (
    HammerAccountRequest,
    HammerOfficeError,
    address_is_hammer_placeholder,
    apply_account_fields,
    create_hammer_account,
    display_name_already_taken,
    extract_csrf_token,
    hammer_office_configured,
    parse_forms,
    playwright_keep_browser_after_submit,
    require_agreement_approval,
    resolve_business_type_value,
    uniquify_display_name,
)


LOGIN_HTML = """
<form action="/session" method="post">
<input name="_csrf_token" type="hidden" value="abc123token">
<input id="user_email" name="user[email]" type="email">
<input id="user_password" name="user[password]" type="password">
<button>Login</button>
</form>
"""

ACCOUNT_FORM_HTML = """
<form action="/accounts" method="post">
<input name="_csrf_token" type="hidden" value="csrf2">
<input name="account[email]" type="email" value="">
<input name="account[first_name]" type="text" value="">
<input name="account[last_name]" type="text" value="">
<input name="account[phone_str]" type="text" value="">
<input name="account[mobile_str]" type="text" value="">
<input name="account[website_url]" type="text" value="">
<input name="account[name]" type="text" value="">
<input name="account[owner_name]" type="text" value="">
<input name="account[legal_name]" type="text" value="">
<input name="account[timezone]" type="text" value="">
<button type="submit">Create account</button>
</form>
"""


class HammerOfficeHelperTests(unittest.TestCase):
    def test_address_placeholder_detection(self) -> None:
        self.assertTrue(address_is_hammer_placeholder("123 Main Street, Seattle, WA 98134"))
        self.assertFalse(address_is_hammer_placeholder("456 Oak Ave, Austin, TX 78701"))

    def test_business_type_aliases(self) -> None:
        self.assertEqual(resolve_business_type_value("LLC"), "Limited Liability Corporation")
        self.assertEqual(resolve_business_type_value("sole prop"), "Sole Proprietorship")
        self.assertEqual(resolve_business_type_value("Corporation"), "Corporation")

    def test_extract_csrf(self) -> None:
        self.assertEqual(extract_csrf_token(LOGIN_HTML), "abc123token")

    def test_parse_account_form(self) -> None:
        forms = parse_forms(ACCOUNT_FORM_HTML)
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["action"], "/accounts")
        self.assertIn("account[email]", forms[0]["fields"])

    def test_apply_account_fields(self) -> None:
        forms = parse_forms(ACCOUNT_FORM_HTML)
        req = HammerAccountRequest(
            email="buyer@dealer.com",
            name="Jane Dealer",
            legal_name="Victory Motors LLC",
            display_name="Victory Motors",
            phone="5125550100",
            cell_phone="5125550101",
            website="victorymotors.com",
            address="123 Main St, Austin, TX 78701",
            business_type="LLC",
            currency="USD",
            dealership_name="Victory Motors",
            role="general-manager",
            selected_plan="Hammer Drive 31-60",
        )
        fields = apply_account_fields(forms[0], req)
        self.assertEqual(fields["account[email]"], "buyer@dealer.com")
        self.assertEqual(fields["account[first_name]"], "Jane")
        self.assertEqual(fields["account[last_name]"], "Dealer")
        self.assertEqual(fields["account[phone_str]"], "5125550100")
        self.assertEqual(fields["account[mobile_str]"], "5125550101")
        self.assertEqual(fields["account[website_url]"], "https://victorymotors.com")
        self.assertEqual(fields["account[name]"], "Victory Motors")
        self.assertEqual(fields["account[legal_name]"], "Victory Motors LLC")
        self.assertEqual(fields["account[timezone]"], "Central Time (US & Canada)")
        self.assertEqual(fields["account[owner_name]"], "Jane Dealer")

    def test_require_approval_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["REALTIME_SALES_APPROVALS_PATH"] = str(Path(tmp) / "a.json")
            try:
                register_pending_agreement("pending@dealer.com")
                with self.assertRaises(HammerOfficeError):
                    require_agreement_approval("pending@dealer.com")
                record_agreement_approval("pending@dealer.com", reply_text="I approve", source="test")
                require_agreement_approval("pending@dealer.com")
            finally:
                os.environ.pop("REALTIME_SALES_APPROVALS_PATH", None)

    def test_create_not_configured(self) -> None:
        os.environ.pop("HAMMER_OFFICE_EMAIL", None)
        os.environ.pop("HAMMER_OFFICE_PASSWORD", None)
        self.assertFalse(hammer_office_configured())
        with self.assertRaises(HammerOfficeError):
            create_hammer_account(
                HammerAccountRequest(email="x@y.com", dealership_name="Acme"),
                skip_approval_check=True,
            )

    def test_display_name_taken_detection(self) -> None:
        self.assertTrue(
            display_name_already_taken("Display name has already been taken"),
        )
        self.assertFalse(display_name_already_taken("Email is invalid"))

    def test_uniquify_display_name_suffix(self) -> None:
        out = uniquify_display_name("Victory Motors")
        self.assertTrue(out.startswith("Victory Motors"))
        self.assertEqual(len(out), len("Victory Motors") + 3)
        self.assertTrue(out[-3:].isdigit())

    def test_keep_browser_after_submit_visible_default(self) -> None:
        os.environ["HAMMER_OFFICE_HEADLESS"] = "0"
        os.environ.pop("HAMMER_OFFICE_KEEP_OPEN_AFTER_SUBMIT", None)
        self.assertTrue(playwright_keep_browser_after_submit())
        os.environ["HAMMER_OFFICE_KEEP_OPEN_AFTER_SUBMIT"] = "0"
        self.assertFalse(playwright_keep_browser_after_submit())


if __name__ == "__main__":
    unittest.main()
