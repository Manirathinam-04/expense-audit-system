"""
Regression tests for the two reported scenarios, run through real Tesseract on real documents.

tests/fixtures holds the reported GST tax invoice (dated 01-07-2017) and the reported hostel ID
card. The card and browser screenshots have personal details blacked out. They live here, not in
uploads/, because the orphan-upload cleanup deletes unreferenced files there.

Nothing in the OCR path is mocked, except where a test simulates an OCR outage or asserts that
OCR is NOT called. No expected value below appears in application code.
"""

import json
import sqlite3
from datetime import date, timedelta

import pytest

import modules.common.ocr_service as ocr_service
import modules.employee.home_upload as home_upload
from conftest import (
    FIXTURES, SEED_ADMIN, SEED_EMPLOYEE, by_label, document_image, new_app, page_text,
    png_bytes, ui_login, ui_logout, ui_nav, ui_upload,
)
from database.db_connection import execute_commit, execute_query, fetch_one
from database.models import submit_expense_claim
from modules.common.document_validator import classify_and_validate_document, DocumentCategory
from modules.common.ocr_service import (
    extract_amount_in_words,
    extract_category,
    extract_currency,
    extract_invoice_date,
    extract_invoice_number,
    extract_total_amount,
    extract_vendor_name,
    process_invoice_file,
)

INVOICE = FIXTURES / "gst_tax_invoice_2017.png"
ID_CARD = FIXTURES / "hostel_id_card_redacted.jpg"
SCREENSHOTS = [
    FIXTURES / "browser_payment_screenshot_redacted.png",
    FIXTURES / "browser_checkout_screenshot_redacted.png",
]
SEEDED_CLAIMS = 2
EXPECTED_EXPIRY_AGE = (date.today() - date(2017, 7, 1)).days


def _claims(db):
    return execute_query("SELECT * FROM expense_claims ORDER BY id", db_path=db)


def _files(uploads):
    return sorted(p.name for p in uploads.iterdir())


def _upload_fixture(at, path, mime="image/png"):
    ui_nav(at, "Upload Invoice")
    ui_upload(at, path.name, path.read_bytes(), mime)
    assert not at.exception
    return at


def _raise_budget(db):
    """Leave expiry as the only possible rejection reason for the 22,833.45 invoice."""
    execute_commit("UPDATE employees SET monthly_budget = 100000, current_balance = 100000 WHERE id = 1", db_path=db)


def _forbid_ocr(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("OCR must not run during review")
    monkeypatch.setattr(ocr_service, "process_invoice_file", fail)
    monkeypatch.setattr(ocr_service, "read_lines", fail)


# =============================================================================
# Scenario 1: the GST tax invoice
# =============================================================================

@pytest.fixture(scope="module")
def invoice_ocr():
    return process_invoice_file(INVOICE, "image/png")


def test_invoice_fields_are_read_from_the_document(invoice_ocr):
    assert invoice_ocr["status"] == "SUCCESS"
    assert invoice_ocr["document_validation"]["category"] == "GENUINE_INVOICE"
    fields = invoice_ocr["fields"]
    assert fields["invoice_number"] == "3"
    assert fields["invoice_date"] == date(2017, 7, 1)
    assert fields["vendor_name"] == "ABC Hardware & Co."
    assert fields["category"] == "Office Supplies & Hardware"
    assert fields["currency"] == "INR"
    assert invoice_ocr["missing_fields"] == []


def test_invoice_grand_total_is_not_a_subtotal_or_tax_figure(invoice_ocr):
    amount = invoice_ocr["fields"]["amount"]
    assert amount == 22833.45
    # Taxable total, total tax and both line amounts all appear on this invoice
    assert amount not in (19600.0, 3234.0, 12544.0, 10290.0, 1617.0)


def test_invoice_buyer_is_not_taken_for_the_vendor(invoice_ocr):
    assert "XYZ" not in invoice_ocr["fields"]["vendor_name"]


def test_invoice_confidence_and_field_evidence_are_measured(invoice_ocr):
    assert 60.0 <= invoice_ocr["confidence"] <= 100.0
    assert invoice_ocr["engine"].startswith("Tesseract")
    evidence = invoice_ocr["field_evidence"]
    assert "22,833.45" in evidence["amount"]["source_text"]
    assert "01-07-2017" in evidence["invoice_date"]["source_text"]
    assert "Invoice No" in evidence["invoice_number"]["source_text"]
    assert all(0 < item["confidence"] <= 100 for item in evidence.values())


# =============================================================================
# Scenario 2: ID cards, browser screenshots and unrelated documents
# =============================================================================

def test_hostel_id_card_is_identified_as_identity_document():
    res = process_invoice_file(ID_CARD, "image/jpeg")
    assert res["status"] == "INVALID_DOCUMENT"
    validation = res["document_validation"]
    assert validation["is_valid"] is False
    assert validation["category"] == "IDENTITY_DOCUMENT"
    assert not any(res["fields"][k] for k in ("invoice_number", "vendor_name", "amount", "invoice_date"))
    assert res["ocr_extracted_fields"] == {}
    assert "REDACTED" in res["raw_text"]  # text of an ID is never passed on


def test_id_card_without_a_website_is_still_an_identity_document():
    """The card must be caught by what it is, not by the URL printed in its footer."""
    text = "HOSTELLER\nD.O.B : 01.01.2001\nBlood Group : O+ve\nHolder's Signature\nSample Engineering College"
    res = classify_and_validate_document(text)
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT


@pytest.mark.parametrize("path", SCREENSHOTS, ids=lambda p: p.stem)
def test_browser_screenshots_are_rejected(path):
    res = process_invoice_file(path, "image/png")
    assert res["status"] == "INVALID_DOCUMENT"
    assert res["document_validation"]["category"] == "NON_INVOICE"
    assert res["fields"]["amount"] is None


def test_unrelated_document_is_rejected(tmp_path):
    path = tmp_path / "letter.png"
    path.write_bytes(document_image([
        "Dear Team,", "The quarterly offsite is confirmed for next month.",
        "Please share your dietary preferences with the organisers.", "Regards, Operations",
    ]))
    res = process_invoice_file(path, "image/png")
    assert res["document_validation"]["is_valid"] is False
    assert res["status"] in ("INVALID_DOCUMENT", "UNCLEAR_DOCUMENT")


def test_blank_image_fails_validation_rather_than_passing_by_default(tmp_path):
    path = tmp_path / "blank.png"
    path.write_bytes(document_image([""]))
    assert process_invoice_file(path, "image/png")["document_validation"]["is_valid"] is False


# =============================================================================
# Field parsers
# =============================================================================

@pytest.mark.parametrize("text, expected", [
    ("Sub Total 1,000.00\nCGST 90.00\nSGST 90.00\nGrand Total ~ 1,180.00", 1180.0),
    ("Grand Total\n1,180.00\nTax Rate 18%", 1180.0),
    ("Subtotal: 500.00\nTax: 90.00\nTotal: 590.00", 590.0),
    ("Total Tax 3,234.00\nAmount Payable : Rs. 7,000.50", 7000.5),
    ("Totals 19,600.00 1,617.00 1,617.00 3,234.00\nRupees One Thousand Only", 1000.0),
    ("Total Amount Before Tax 800.00\nNet Payable 944.00", 944.0),
    ("Taxable Amt. 9,800.00\nCGST 245.00", None),
])
def test_grand_total_is_distinguished_from_subtotal_and_tax(text, expected):
    assert extract_total_amount(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("Rupees Twenty Two Thousand Eight Hundred Thirty Three and Paisa Forty Five Only", 22833.45),
    ("Rupees One Lakh Five Thousand Only", 105000.0),
    ("Two Hundred Rupees Only", 200.0),
    ("Rupees Garbled Text Only", None),
])
def test_amount_in_words(text, expected):
    assert extract_amount_in_words(text) == expected


def test_disagreeing_amount_in_words_is_flagged_not_silently_trusted(tmp_path):
    path = tmp_path / "mismatch.png"
    path.write_bytes(document_image([
        "Northwind Traders Pvt Ltd", "TAX INVOICE", "Invoice No: NW-7", "Invoice Date: 01-10-2026",
        "GSTIN: 33AABCN1234F1Z5", "Grand Total: 5,000.00", "Rupees Four Thousand Only",
    ]))
    res = process_invoice_file(path, "image/png")
    assert res["status"] == "PARTIAL"  # PARTIAL routes the claim to Manual Review
    assert res["warnings"]


def test_invoice_date_is_not_taken_from_other_printed_dates():
    assert extract_invoice_date("Due Date: 30-09-2026\nInvoice Date: 01-09-2026") == date(2026, 9, 1)
    assert extract_invoice_date("D.O.B : 10.10.2004\nPhone 12345") is None
    assert extract_invoice_date("Due Date: 30-09-2026") is None


def test_short_invoice_number_is_read_only_with_a_label():
    assert extract_invoice_number("Invoice No. : 3 Dated : 01-07-2017") == "3"
    assert extract_invoice_number("Invoice Note: see attached 3") is None


def test_vendor_ignores_the_buyer_block():
    assert extract_vendor_name("Bill To:\nGlobex Hardware Pvt Ltd\nAcme Traders\n") == "Acme Traders"


def test_currency_needs_evidence_and_ignores_stray_ocr_glyphs():
    assert extract_currency("Share $ your experience € here £") is None
    assert extract_currency("no money words here") is None
    assert extract_currency("Total $ 45.00") == "USD"


def test_category_uses_whole_words_and_never_guesses():
    assert extract_category("Corporate Training Workshop") == "Training & Professional Development"
    assert extract_category("Phone: 12345 Email: a@b.c") is None
    assert extract_category("cola and scabbard") is None
    assert extract_category("general text") is None


# =============================================================================
# Employee screen: invalid documents never reach invoice details or SQLite
# =============================================================================

@pytest.mark.parametrize("path, mime", [
    (ID_CARD, "image/jpeg"),
    (SCREENSHOTS[0], "image/png"),
    (SCREENSHOTS[1], "image/png"),
], ids=lambda v: getattr(v, "stem", None))
def test_invalid_document_is_blocked_on_the_upload_screen(app_env, path, mime):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    files_before = _files(app_env.uploads)
    _upload_fixture(at, path, mime)

    assert any("Invalid document" in e.value for e in at.error)
    assert at.session_state["current_page"] == "Upload Invoice"
    assert "active_audit" not in at.session_state
    assert not [t for t in at.text_input if t.label == "Invoice Number *"]
    assert not [b for b in at.button if b.label == "Run Audit"]
    assert len(_claims(app_env.db)) == SEEDED_CLAIMS
    assert _files(app_env.uploads) == files_before  # the rejected file is not kept

    logged = fetch_one(
        "SELECT description FROM activity_logs WHERE action = 'DOCUMENT_REJECTED' ORDER BY id DESC LIMIT 1",
        db_path=app_env.db,
    )
    assert logged and path.name not in logged["description"]


def test_details_page_cannot_be_opened_after_a_rejection(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    _upload_fixture(at, ID_CARD, "image/jpeg")
    at.session_state["current_page"] = "Extracted Details"
    at.run()
    assert not [b for b in at.button if b.label == "Run Audit"]


def test_tampered_draft_is_refused_on_the_details_page(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at)
    at.session_state["active_audit"]["is_valid_document"] = False
    at.run()
    assert not [b for b in at.button if b.label == "Run Audit"]


@pytest.mark.parametrize("outage", ["engine_missing", "package_missing", "crash"])
def test_ocr_outage_blocks_upload_instead_of_opening_manual_entry(app_env, monkeypatch, outage):
    """This is the reported bug: OCR failing silently must never read as 'document accepted'."""
    if outage == "engine_missing":
        monkeypatch.setattr(ocr_service, "find_tesseract_executable", lambda: None)
    elif outage == "package_missing":
        monkeypatch.setattr(ocr_service, "HAS_PYTESSERACT", False)
    else:
        def crash(*_args, **_kwargs):
            raise OSError("tesseract crashed")
        monkeypatch.setattr(home_upload, "process_invoice_file", crash)

    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    files_before = _files(app_env.uploads)
    _upload_fixture(at, INVOICE)

    assert any("OCR service is unavailable" in e.value for e in at.error)
    assert "active_audit" not in at.session_state
    assert len(_claims(app_env.db)) == SEEDED_CLAIMS
    assert _files(app_env.uploads) == files_before


# =============================================================================
# Backend: invalid documents cannot create SQLite records by any route
# =============================================================================

def _submit_kwargs(**extra):
    base = dict(
        actor_user_id=2, requested_employee_id=1, category="Miscellaneous", amount=50.0,
        expense_date=date.today(), merchant_name="Vendor", description="d", invoice_path="f.png",
        invoice_filename="f.png", invoice_file_size=1, invoice_mime_type="image/png",
    )
    base.update(extra)
    return base


@pytest.mark.parametrize("evidence", [
    {},  # no OCR at all: what the broken upload screen used to send
    {"ocr_raw_text": "", "document_validation_status": "GENUINE_INVOICE"},
    {"ocr_raw_text": "Blood Group B+ Holder's Signature Sample College", "document_validation_status": "GENUINE_INVOICE"},
    {"ocr_raw_text": "TAX INVOICE GSTIN Grand Total 100.00", "document_validation_status": "PENDING"},
], ids=["no-evidence", "empty-text", "forged-status", "unvalidated"])
def test_submission_fails_closed_without_genuine_evidence(app_env, evidence):
    stored = app_env.uploads / "f.png"
    stored.write_bytes(png_bytes())
    with pytest.raises(ValueError, match="Invalid document"):
        submit_expense_claim(db_path=app_env.db, **_submit_kwargs(**evidence))
    assert len(_claims(app_env.db)) == SEEDED_CLAIMS
    assert not stored.exists()


@pytest.mark.parametrize("column, value", [
    ("ocr_status", "INVALID_DOCUMENT"),
    ("document_validation_status", "IDENTITY_DOCUMENT"),
    ("document_validation_status", "NON_INVOICE"),
])
def test_sqlite_trigger_refuses_invalid_document_rows(app_env, column, value):
    conn = sqlite3.connect(app_env.db)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="Invalid document"):
            conn.execute(
                "INSERT INTO expense_claims (claim_reference, employee_id, category, amount, expense_date, "
                f"merchant_name, invoice_path, invoice_filename, invoice_file_size, invoice_mime_type, {column}) "
                "VALUES ('CLM-X', 1, 'Miscellaneous', 10, '2026-01-01', 'V', 'p', 'p', 1, 'image/png', ?)",
                (value,),
            )
    finally:
        conn.close()
    assert len(_claims(app_env.db)) == SEEDED_CLAIMS


# =============================================================================
# Employee -> SQLite -> Admin workflow for the invoice
# =============================================================================

def _submit_sample_invoice(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    _upload_fixture(at, INVOICE)
    assert at.session_state["current_page"] == "Extracted Details"
    return at


def _run_audit(at):
    by_label(at.button, "Run Audit").click()
    at.run()
    assert not at.exception
    return at


def _open_review(claim_id):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(at, "Audit Review Queue")
    by_label(at.selectbox, "Review claim").set_value(claim_id)
    at.run()
    assert not at.exception
    return at


def test_upload_screen_prefills_the_form_from_ocr(app_env):
    at = _submit_sample_invoice(app_env)
    assert by_label(at.text_input, "Invoice Number *").value == "3"
    assert by_label(at.date_input, "Invoice Date *").value == date(2017, 7, 1)
    assert by_label(at.text_input, "Vendor Name *").value == "ABC Hardware & Co."
    assert by_label(at.selectbox, "Expense Category *").value == "Office Supplies & Hardware"
    assert by_label(at.selectbox, "Currency *").value == "INR"
    assert by_label(at.number_input, "Claim Amount (₹) *").value == 22833.45


def test_ocr_evidence_is_persisted_to_sqlite(app_env):
    _run_audit(_submit_sample_invoice(app_env))
    claim = _claims(app_env.db)[-1]
    assert (claim["invoice_number"], claim["expense_date"]) == ("3", "2017-07-01")
    assert (claim["merchant_name"], claim["amount"], claim["currency"]) == ("ABC Hardware & Co.", 22833.45, "INR")
    assert claim["ocr_status"] == "SUCCESS"
    assert claim["document_validation_status"] == "GENUINE_INVOICE"
    assert 60.0 <= claim["ocr_confidence"] <= 100.0
    assert "22,833.45" in claim["ocr_raw_text"]

    stored = json.loads(claim["extracted_fields_json"])
    assert stored["ocr_extracted"]["invoice_date"] == "2017-07-01"
    assert stored["ocr_extracted"]["amount"] == 22833.45
    assert set(stored["field_sources"].values()) == {"OCR_EXTRACTED"}
    assert stored["field_evidence"]["amount"]["confidence"] > 0
    assert stored["ocr_engine"].startswith("Tesseract")
    assert stored["document_validation"]["category"] == "GENUINE_INVOICE"


def test_sample_invoice_is_rejected_for_exceeding_90_days(app_env):
    _raise_budget(app_env.db)  # expiry alone must be enough to reject
    at = _run_audit(_submit_sample_invoice(app_env))
    claim = _claims(app_env.db)[-1]
    ui_logout(at)

    at = _open_review(claim["id"])
    text = page_text(at)
    assert 'tone-text-red">Reject<' in text
    assert f"{EXPECTED_EXPIRY_AGE} days old" in text
    assert "permitted 90-day claim validity period" in text

    stored = fetch_one("SELECT * FROM expense_claims WHERE id = ?", (claim["id"],), db_path=app_env.db)
    assert stored["agent_recommendation"] == "Reject"
    assert "exceeds available budget" not in stored["agent_decision_reasons"]
    verdict = json.loads(stored["audit_results_json"])
    assert verdict["verification_statuses"]["expiry_verification"] == "REJECTED"
    assert verdict["verification_statuses"]["document_classification"] == "PASSED"


def test_changing_the_entered_date_does_not_evade_the_expiry_rule(app_env):
    _raise_budget(app_env.db)
    at = _submit_sample_invoice(app_env)
    by_label(at.date_input, "Invoice Date *").set_value(date.today() - timedelta(days=1))
    _run_audit(at)
    claim = _claims(app_env.db)[-1]
    assert claim["expense_date"] == str(date.today() - timedelta(days=1))
    ui_logout(at)

    at = _open_review(claim["id"])
    text = page_text(at)
    assert 'tone-text-red">Reject<' in text
    assert "01-07-2017" in text and "Employee Corrected" in text


def test_recent_invoice_is_not_rejected_by_the_expiry_rule(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at)
    assert by_label(at.date_input, "Invoice Date *").value == date.today()
    _run_audit(at)
    claim = _claims(app_env.db)[-1]
    ui_logout(at)
    _open_review(claim["id"])
    stored = fetch_one("SELECT audit_results_json j FROM expense_claims WHERE id = ?", (claim["id"],), db_path=app_env.db)
    assert json.loads(stored["j"])["verification_statuses"]["expiry_verification"] == "PASSED"


def test_admin_review_shows_persisted_evidence_without_running_ocr(app_env, monkeypatch):
    at = _run_audit(_submit_sample_invoice(app_env))
    claim = _claims(app_env.db)[-1]
    ui_logout(at)

    _forbid_ocr(monkeypatch)
    # The invoice file itself is gone too: review can only be using what SQLite holds
    (app_env.uploads / claim["invoice_path"]).unlink()
    at = _open_review(claim["id"])

    text = page_text(at)
    assert "ABC Hardware &amp; Co." in text
    assert "2017-07-01" in text
    assert "₹ 22,833.45" in text
    assert "Extracted via OCR" in text
    assert f"{claim['ocr_confidence']:.1f}%" in text
    assert "Tesseract" in text
    assert [c for c in at.get("code") if "22,833.45" in c.value]
    after = fetch_one("SELECT ocr_raw_text, ocr_confidence, extracted_fields_json FROM expense_claims WHERE id = ?",
                      (claim["id"],), db_path=app_env.db)
    assert (after["ocr_raw_text"], after["ocr_confidence"], after["extracted_fields_json"]) == (
        claim["ocr_raw_text"], claim["ocr_confidence"], claim["extracted_fields_json"])


def test_claim_without_ocr_is_not_presented_as_ocr_verified(app_env, monkeypatch):
    """Claims filed while OCR was broken stay reviewable and are labelled for what they are."""
    _forbid_ocr(monkeypatch)
    at = _open_review(2)
    text = page_text(at)
    assert "No OCR evidence was recorded" in text
    assert "Extracted via OCR" not in text
    assert 'tone-text-amber">Manual Review<' in text


def test_decided_claim_keeps_its_stored_recommendation(app_env):
    execute_commit("UPDATE expense_claims SET agent_recommendation = 'Approve' WHERE id = 1", db_path=app_env.db)
    _open_review(1)
    row = fetch_one("SELECT agent_recommendation r FROM expense_claims WHERE id = 1", db_path=app_env.db)
    assert row["r"] == "Approve"
