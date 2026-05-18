"""Tests for agreement I approve persistence."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agreement_approvals import (
    agreement_approval_status,
    record_agreement_approval,
    register_pending_agreement,
    reply_indicates_approval,
)


class AgreementApprovalsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._store = Path(self._tmpdir.name) / "approvals.json"
        os.environ["REALTIME_SALES_APPROVALS_PATH"] = str(self._store)

    def tearDown(self) -> None:
        os.environ.pop("REALTIME_SALES_APPROVALS_PATH", None)
        self._tmpdir.cleanup()

    def test_reply_detection(self) -> None:
        self.assertTrue(reply_indicates_approval("I approve"))
        self.assertTrue(reply_indicates_approval("Yes, I approved the terms"))
        self.assertFalse(reply_indicates_approval("sounds good"))

    def test_pending_then_approved(self) -> None:
        register_pending_agreement("buyer@dealer.com", dealership="Acme", product_line="hammer_connect")
        pending = agreement_approval_status("buyer@dealer.com")
        self.assertFalse(pending["approved"])
        self.assertTrue(pending.get("pending"))

        record_agreement_approval("buyer@dealer.com", reply_text="I approve", source="test")
        approved = agreement_approval_status("buyer@dealer.com")
        self.assertTrue(approved["approved"])
        self.assertIn("approvedAt", approved)

    def test_reject_without_i_approve_phrase(self) -> None:
        register_pending_agreement("x@dealer.com")
        record_agreement_approval("x@dealer.com", reply_text="thanks", source="test")
        status = agreement_approval_status("x@dealer.com")
        self.assertFalse(status["approved"])


if __name__ == "__main__":
    unittest.main()
