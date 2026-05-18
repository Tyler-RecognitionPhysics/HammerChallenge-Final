"""One-off: test Hammer Office account creation for Tylers auto 555."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# server/ on path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from agreement_approvals import record_agreement_approval
from hammer_office import HammerAccountRequest, hammer_office_configured, use_playwright
from hammer_office_session import (
    fill_hammer_account_field,
    open_hammer_account_form,
)

DEALERSHIP = "Tylers auto 555"
EMAIL = os.environ.get("HAMMER_TEST_EMAIL", "tbennett6025@gmail.com").strip().lower()


def main() -> int:
    if not hammer_office_configured():
        print("ERROR: Set HAMMER_OFFICE_EMAIL and HAMMER_OFFICE_PASSWORD in server/.env")
        return 1
    if not use_playwright():
        print("ERROR: Set HAMMER_OFFICE_USE_PLAYWRIGHT=1 for incremental account test")
        return 1

    print(f"Testing account creation — dealership={DEALERSHIP!r} email={EMAIL}")
    record_agreement_approval(EMAIL, reply_text="I approve", source="test_script")

    print("Opening Hammer Office (visible browser) — watch the form fill…")
    open_result = open_hammer_account_form(
        EMAIL,
        dealership_name=DEALERSHIP,
        name="Tyler Bennett",
    )
    print("open_form:", json.dumps(open_result, indent=2))
    prefilled = open_result.get("prefilled") or []
    if "email" not in prefilled:
        print("WARN: email was not prefilled on open — check login / form")

    steps: list[tuple[str, str]] = [
        ("business_type", "Limited Liability Corporation"),
        ("phone", "5125550555"),
        ("website", "tylersauto555.com"),
        ("address", "555 Auto Row, Austin, TX 78701"),
        ("role", "owner"),
    ]
    for field, value in steps:
        print(f"\n--- fill {field} ---")
        result = fill_hammer_account_field(EMAIL, field, value)
        print(json.dumps(result, indent=2))
        if result.get("account_created"):
            print("\nSUCCESS — account created")
            print("account_url:", result.get("account_url"))
            return 0

    print("\nFAILED — account was not auto-created after role")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
