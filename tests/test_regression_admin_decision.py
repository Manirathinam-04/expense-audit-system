"""
Regression tests - Administrator Decision UI.

- Approved / Rejected claims: decision form and buttons are hidden; a read-only final
  decision card shows status, remarks, reviewer and decision date.
- Pending / Manual Review claims: the decision panel stays available.
- The automated audit recommendation is shown separately from the admin's final decision.
- Rejected claims are never deleted and stay visible in history.
- Backend refuses decisions on already-final claims when called from the decision UI.

Fresh seed (see init_db): claim 1 = CLM-2026-0001 Approved, claim 2 = CLM-2026-0002 Pending,
both for employee 1 (john.doe, balance 3320 = 3500 - 180 approved).
"""

import pytest

from conftest import SEED_ADMIN, SEED_EMPLOYEE, new_app, by_label, page_text, ui_login, ui_nav
from database.db_connection import fetch_one, get_db_connection
from database.models import (
    update_claim_status,
    ClaimAlreadyFinalizedError,
    FINAL_CLAIM_STATUSES,
)

DECISION_BUTTONS = {"Approve", "Manual Review", "Reject"}
APPROVED_ID, PENDING_ID = 1, 2


def _claim(db, cid):
    return fetch_one("SELECT * FROM expense_claims WHERE id = ?", (cid,), db_path=db)


def _balance(db):
    return fetch_one("SELECT current_balance b FROM employees WHERE id = 1", db_path=db)["b"]


def _open_review(claim_id):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(at, "Audit Review Queue")
    by_label(at.selectbox, "Review claim").set_value(claim_id)
    at.run()
    assert not at.exception
    return at


def _attach_genuine_ocr_evidence(db):
    """Give the seeded pending claim the evidence a claim filed through OCR carries."""
    with get_db_connection(db) as conn:
        conn.execute(
            "UPDATE expense_claims SET ocr_status = 'SUCCESS', ocr_confidence = 91.0, invoice_number = 'DL-100', "
            "document_validation_status = 'GENUINE_INVOICE', ocr_raw_text = ? WHERE id = ?",
            ("TAX INVOICE\nInvoice No: DL-100\nGSTIN: 33AABCN1234F1Z5\nGrand Total: 200.00", PENDING_ID),
        )


def _buttons(at):
    return {b.label for b in at.button}


def _assert_read_only_final(at, status):
    text = page_text(at)
    assert not DECISION_BUTTONS & _buttons(at), "decision buttons still shown for a final claim"
    assert "Administrator Decision</h3>" not in text
    assert not [t for t in at.text_input if t.label == "Decision remarks"]
    assert "Administrator Final Decision" in text
    assert f"pill-{'green' if status == 'Approved' else 'red'}\">{status}</span>" in text
    assert "Reviewed By" in text and "Decision Date" in text
    return text


# ---------------- Approved ----------------

def test_approved_claim_shows_read_only_final_decision(app_env):
    at = _open_review(APPROVED_ID)
    text = _assert_read_only_final(at, "Approved")
    assert "Pre-approved engineering tooling expense." in text
    assert "2026-10-16 11:00:00 (UTC)" in text
    assert ">admin<" in text  # reviewer


def test_approving_pending_claim_switches_to_read_only(app_env):
    at = _open_review(PENDING_ID)
    before = _balance(app_env.db)
    by_label(at.button, "Approve").click()
    at.run()
    c = _claim(app_env.db, PENDING_ID)
    assert c["status"] == "Approved" and c["reviewed_by"] == 1 and c["reviewed_at"]
    assert _balance(app_env.db) == before - c["amount"]
    _assert_read_only_final(at, "Approved")
    assert any("saved as Approved" in s.value for s in at.success)


# ---------------- Rejected ----------------

def test_reject_saves_decision_and_hides_panel(app_env):
    at = _open_review(PENDING_ID)
    assert DECISION_BUTTONS <= _buttons(at)
    before = _balance(app_env.db)
    by_label(at.text_input, "Decision remarks").input("Duplicate travel booking")
    by_label(at.button, "Reject").click()
    at.run()

    c = _claim(app_env.db, PENDING_ID)
    assert c["status"] == "Rejected"
    assert c["admin_remarks"] == "Duplicate travel booking"
    assert c["reviewed_by"] == 1 and c["reviewed_at"]
    assert _balance(app_env.db) == before  # rejection never deducts

    text = _assert_read_only_final(at, "Rejected")
    assert "Duplicate travel booking" in text
    assert f"{c['reviewed_at']} (UTC)" in text
    assert "Not Deducted (Rejected)" in text
    assert any("saved as Rejected" in s.value for s in at.success)


def test_rejected_claim_stays_read_only_after_navigation_and_relogin(app_env):
    update_claim_status(PENDING_ID, "Rejected", 1, "No receipt", db_path=app_env.db)
    at = _open_review(PENDING_ID)
    _assert_read_only_final(at, "Rejected")
    ui_nav(at, "Executive Dashboard")
    ui_nav(at, "Audit Review Queue")
    by_label(at.selectbox, "Review claim").set_value(PENDING_ID)
    at.run()
    _assert_read_only_final(at, "Rejected")


def test_rejected_claim_kept_in_history_with_invoice_details(app_env):
    original = _claim(app_env.db, PENDING_ID)
    update_claim_status(PENDING_ID, "Rejected", 1, "Not eligible", db_path=app_env.db)
    c = _claim(app_env.db, PENDING_ID)
    for field in ("claim_reference", "employee_id", "amount", "merchant_name", "expense_date",
                  "invoice_path", "invoice_filename", "invoice_file_size", "invoice_mime_type", "submitted_at"):
        assert c[field] == original[field], field
    assert fetch_one("SELECT COUNT(*) n FROM expense_claims WHERE status='Rejected'", db_path=app_env.db)["n"] == 1

    admin = ui_login(new_app(), *SEED_ADMIN, "Admin")
    assert "Delta Airlines" in page_text(admin)  # dashboard recent claims table
    ui_nav(admin, "Audit Review Queue")
    assert any("CLM-2026-0002" in o for o in by_label(admin.selectbox, "Review claim").options)

    emp = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    assert "Delta Airlines" in page_text(emp)  # My Expense History
    ui_nav(emp, "My Claims")
    by_label(emp.selectbox, "Claim").set_value(PENDING_ID)
    emp.run()
    text = page_text(emp)
    assert 'pill-red">Rejected</span>' in text and "Not eligible" in text
    assert not DECISION_BUTTONS & _buttons(emp)


# ---------------- Pending / Manual Review ----------------

def test_pending_claim_keeps_decision_panel(app_env):
    at = _open_review(PENDING_ID)
    assert DECISION_BUTTONS <= _buttons(at)
    assert "Administrator Decision</h3>" in page_text(at)
    assert "Administrator Final Decision" not in page_text(at)


def test_manual_review_keeps_panel_open_and_saves_remarks(app_env):
    at = _open_review(PENDING_ID)
    by_label(at.text_input, "Decision remarks").input("Need hotel folio")
    by_label(at.button, "Manual Review").click()
    at.run()
    c = _claim(app_env.db, PENDING_ID)
    assert c["status"] == "Pending" and c["admin_remarks"] == "Need hotel folio" and c["reviewed_by"] == 1
    assert DECISION_BUTTONS <= _buttons(at)
    assert "Administrator Final Decision" not in page_text(at)
    # ...and a final decision can still be made afterwards
    by_label(at.button, "Reject").click()
    at.run()
    assert _claim(app_env.db, PENDING_ID)["status"] == "Rejected"
    _assert_read_only_final(at, "Rejected")


def test_under_review_status_keeps_panel_open(app_env):
    with get_db_connection(app_env.db) as conn:
        conn.execute("UPDATE expense_claims SET status='Under Review' WHERE id=?", (PENDING_ID,))
    at = _open_review(PENDING_ID)
    assert DECISION_BUTTONS <= _buttons(at)
    assert 'pill-amber">Manual Review</span>' in page_text(at)


# ---------------- Recommendation vs. decision ----------------

def test_override_shows_recommendation_and_decision_separately(app_env):
    _attach_genuine_ocr_evidence(app_env.db)
    at = _open_review(PENDING_ID)
    text = page_text(at)
    assert "Automated Audit Recommendation" in text and 'tone-text-green">Approve<' in text
    # no visible label that could be mistaken for the administrator's decision
    assert 'final-rec-title">Final Recommendation' not in text
    assert 'final-rec-title">Automated Audit Recommendation' in text
    by_label(at.text_input, "Decision remarks").input("Vendor not on approved list")
    by_label(at.button, "Reject").click()
    at.run()
    text = page_text(at)
    assert 'tone-text-green">Approve<' in text  # automated result still shown, clearly labelled
    assert "Administrator override" in text
    assert "recommended <strong>Approve</strong>" in text and "final decision of the administrator is <strong>Rejected</strong>" in text
    assert 'pill-green">Approved</span>' not in text  # no contradictory final status


def test_matching_decision_is_reported_as_agreement(app_env):
    _attach_genuine_ocr_evidence(app_env.db)
    at = _open_review(PENDING_ID)
    by_label(at.button, "Approve").click()
    at.run()
    text = page_text(at)
    assert "matches the automated recommendation" in text and "Administrator override" not in text


# ---------------- Backend / race safety ----------------

@pytest.mark.parametrize("final_status", FINAL_CLAIM_STATUSES)
@pytest.mark.parametrize("attempt", ["Approved", "Rejected", "Pending"])
def test_backend_refuses_decision_ui_update_on_final_claim(app_env, final_status, attempt):
    update_claim_status(PENDING_ID, final_status, 1, "final", db_path=app_env.db)
    before = (_claim(app_env.db, PENDING_ID), _balance(app_env.db))
    with pytest.raises(ClaimAlreadyFinalizedError):
        update_claim_status(PENDING_ID, attempt, 1, "late click", db_path=app_env.db, only_if_open=True)
    assert (_claim(app_env.db, PENDING_ID), _balance(app_env.db)) == before


def test_stale_decision_form_cannot_override_final_decision(app_env):
    at = _open_review(PENDING_ID)          # panel rendered while claim is Pending
    update_claim_status(PENDING_ID, "Rejected", 1, "Rejected elsewhere", db_path=app_env.db)
    before = _balance(app_env.db)
    by_label(at.button, "Approve").click()  # click on the stale form
    at.run()
    assert not at.exception
    c = _claim(app_env.db, PENDING_ID)
    assert c["status"] == "Rejected" and c["admin_remarks"] == "Rejected elsewhere"
    assert _balance(app_env.db) == before
    _assert_read_only_final(at, "Rejected")


def test_backend_default_transitions_unchanged(app_env):
    """Budget-transition behaviour from the previous fix (approve -> reject refund) is preserved."""
    before = _balance(app_env.db)
    update_claim_status(PENDING_ID, "Approved", 1, db_path=app_env.db)
    update_claim_status(PENDING_ID, "Rejected", 1, "Refund after approval", db_path=app_env.db)
    assert _balance(app_env.db) == before
