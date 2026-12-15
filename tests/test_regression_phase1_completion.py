"""
Regression tests - Phase 1 completion.

Navigation per role, admin invoice preview, sidebar rendering, mandatory rejection reason
and employee visibility, INR currency / seed balance / demo invoices, budget management,
claim history, login lockout, password policy, case-insensitive identity, upload hardening
(MIME mismatch, decompression bomb, orphan cleanup), DB migrations / non-negative balance,
generated initial credentials, maintenance tool and the Total Employees KPI.

All write tests use temporary databases and temporary upload folders.
"""

import hashlib
import io
import os
import sqlite3
import time
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from conftest import (
    SEED_ADMIN, SEED_EMPLOYEE, new_app, by_label, page_text, png_bytes, pdf_bytes, document_image,
    ui_login, ui_nav, ui_logout, ui_upload, ui_fill_invoice, goto,
)
import config as _config
from authentication.auth_service import (
    authenticate_user, register_employee, validate_password_strength,
    GENERIC_LOGIN_ERROR,
)
from authentication.authorization import AuthorizationError
from database.db_connection import fetch_one, execute_query, get_db_connection, init_db, DEMO_INVOICES
from database.models import (
    update_claim_status, get_authorized_invoice, toggle_employee_status, create_claim_record,
    RejectionReasonRequiredError,
)
from database.migrations import apply_migrations, get_schema_version, LATEST_VERSION
from database import maintenance
from modules.invoice_upload import validate_invoice_file, cleanup_orphaned_uploads
from modules.budget_management import budget_rows

ADMIN_NAV_LABELS = ["Executive Dashboard", "Audit Review Queue", "Employees", "Budget Management", "Settings"]
EMPLOYEE_NAV_LABELS = ["Employee Dashboard", "Upload Invoice", "My Claims", "Claim History", "Profile / Settings"]
PENDING_ID = 2  # seeded CLM-2026-0002 (Delta Airlines, Pending)


class _Upload:
    """Minimal stand-in for Streamlit's UploadedFile."""

    def __init__(self, name, data):
        self.name, self._buf, self.size = name, io.BytesIO(data), len(data)

    def seek(self, pos):
        self._buf.seek(pos)

    def read(self):
        return self._buf.read()


def _register(db, username, full_name="Second Employee", email=None, password="Secure@2026!"):
    ok, msg, emp = register_employee(
        username=username, email=email or f"{username}@company.com", password=password,
        full_name=full_name, department="Operations", designation="Analyst",
        monthly_budget=2500.0, created_by_admin_id=1, db_path=db,
    )
    assert ok, msg
    return emp


def _nav_options(at):
    return [o.split(": ", 1)[-1] for o in at.radio(key="sidebar_nav_radio").options]


def _elements(at, kind):
    return list(at.get(kind))


def _submit_claim_via_ui(at, name="taxi.png", data=None, mime="image/png", vendor="City Taxi", amount=120.0):
    ui_nav(at, "Upload Invoice")
    ui_upload(at, name, data, mime)
    ui_fill_invoice(at, vendor=vendor, amount=amount, number="TX-1001")
    by_label(at.button, "Run Audit").click()
    at.run()
    assert not at.exception
    return fetch_one("SELECT * FROM expense_claims ORDER BY id DESC LIMIT 1", db_path=None)


def _open_admin_review(claim_id):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(at, "Audit Review Queue")
    by_label(at.selectbox, "Review claim").set_value(claim_id)
    at.run()
    assert not at.exception
    return at


# =====================================================================
# 1. Role-based navigation
# =====================================================================

def test_admin_menu_exact(app_env):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    assert _nav_options(at) == ADMIN_NAV_LABELS
    assert by_label(at.button, "Sign Out")
    assert not [o for o in _nav_options(at) if "Upload" in o or "Report" in o]


def test_employee_menu_exact(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    assert _nav_options(at) == EMPLOYEE_NAV_LABELS
    assert by_label(at.button, "Sign Out")
    for label in EMPLOYEE_NAV_LABELS:
        ui_nav(at, label)
        assert not at.exception, label


@pytest.mark.parametrize("page", ["Upload Invoice", "Extracted Details", "Claim History", "Home", "Submit Invoice"])
def test_admin_forced_onto_employee_page_is_redirected(app_env, page):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    goto(at, page)
    assert at.session_state["current_page"] == "Dashboard"
    assert not _elements(at, "file_uploader")
    assert not [b for b in at.button if b.label in ("Start Audit", "Run Audit")]
    assert "Executive Dashboard" in page_text(at)


@pytest.mark.parametrize("page", ["Employee Management", "Budget Management"])
def test_employee_forced_onto_admin_page_is_redirected(app_env, page):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    goto(at, page)
    assert at.session_state["current_page"] == "Dashboard"
    assert "Budget Management" not in page_text(at) and "Employee Governance" not in page_text(at)


def test_upload_and_details_pages_refuse_admin_server_side(app_env):
    """Even when called directly (bypassing the router) the employee-only pages refuse an admin."""
    from streamlit.testing.v1 import AppTest

    def page():
        from modules.home_upload import render_home_upload_page
        from modules.extracted_details import render_extracted_details_page
        from modules.claim_history import render_claim_history_page
        admin = {"id": 1, "username": "admin", "role": "employee"}  # forged role, real admin id
        render_home_upload_page(admin)
        render_extracted_details_page(admin)
        render_claim_history_page(admin)

    at = AppTest.from_function(page)
    at.run()
    assert len([e for e in at.error if "Access denied" in e.value]) == 3
    assert not list(at.get("file_uploader"))


def test_budget_page_refuses_employee_server_side(app_env):
    from streamlit.testing.v1 import AppTest

    def page():
        from modules.budget_management import render_budget_management
        render_budget_management({"id": 2, "username": "john.doe", "role": "admin"})  # forged role

    at = AppTest.from_function(page)
    at.run()
    assert any("Access denied" in e.value for e in at.error)


# =====================================================================
# 2. Admin invoice preview
# =====================================================================

@pytest.mark.parametrize("ext,fmt,mime", [("png", "PNG", "image/png"), ("jpg", "JPEG", "image/jpeg")])
def test_admin_previews_uploaded_image_end_to_end(app_env, ext, fmt, mime):
    emp = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    claim = _submit_claim_via_ui(emp, f"receipt.{ext}", png_bytes(fmt), mime)
    assert claim["employee_id"] == 1 and claim["invoice_mime_type"] == mime
    ui_logout(emp)

    at = _open_admin_review(claim["id"])
    assert _elements(at, "image"), "invoice image not rendered for admin"
    downloads = [d.proto.label for d in _elements(at, "download_button")]
    assert "⬇️ Download Invoice Image" in downloads
    assert "missing from storage" not in " ".join(w.value for w in at.warning)


def test_admin_previews_pdf_as_download(app_env):
    emp = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    claim = _submit_claim_via_ui(emp, "hotel.pdf", pdf_bytes(), "application/pdf")
    ui_logout(emp)
    at = _open_admin_review(claim["id"])
    assert "⬇️ Download Invoice PDF" in [d.proto.label for d in _elements(at, "download_button")]
    assert any("PDF Invoice Document Attached" in i.value for i in at.info)


def test_seeded_demo_invoice_preview_is_available(app_env):
    at = _open_admin_review(PENDING_ID)
    assert "⬇️ Download Invoice PDF" in [d.proto.label for d in _elements(at, "download_button")]


def test_missing_invoice_file_handled_gracefully(app_env):
    (app_env.uploads / "demo_invoice_delta.pdf").unlink()
    at = _open_admin_review(PENDING_ID)
    assert any("missing from storage" in w.value for w in at.warning)
    assert not _elements(at, "download_button")
    assert {"Approve", "Reject", "Manual Review"} <= {b.label for b in at.button}  # review still possible


def test_corrupt_invoice_image_handled_gracefully(app_env):
    emp = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    claim = _submit_claim_via_ui(emp, "ok.png")
    (app_env.uploads / claim["invoice_path"]).write_bytes(b"\x89PNG\r\n\x1a\n-not-really-a-png")
    at = _open_admin_review(claim["id"])
    assert not at.exception
    assert any("could not be displayed" in w.value for w in at.warning)
    assert "⬇️ Download Invoice Image" in [d.proto.label for d in _elements(at, "download_button")]


def test_invoice_authorization_rules(app_env):
    other = _register(app_env.db, "other.emp")
    # admin: any claim
    assert get_authorized_invoice(1, PENDING_ID, db_path=app_env.db)["invoice_path"] == "demo_invoice_delta.pdf"
    # owner employee
    assert get_authorized_invoice(2, PENDING_ID, db_path=app_env.db)
    # another employee
    with pytest.raises(AuthorizationError):
        get_authorized_invoice(other["user_id"], PENDING_ID, db_path=app_env.db)
    # unknown user / unknown claim
    with pytest.raises(AuthorizationError):
        get_authorized_invoice(4242, PENDING_ID, db_path=app_env.db)
    with pytest.raises(AuthorizationError):
        get_authorized_invoice(1, 4242, db_path=app_env.db)
    # deactivated owner loses access
    toggle_employee_status(1, "Inactive", db_path=app_env.db, actor_user_id=1)
    with pytest.raises(AuthorizationError):
        get_authorized_invoice(2, PENDING_ID, db_path=app_env.db)


def test_employee_sees_own_invoice_but_not_others(app_env):
    other = _register(app_env.db, "other.emp", "Other Person")
    at = ui_login(new_app(), "other.emp", "Secure@2026!", "Employee")
    ui_nav(at, "My Claims")
    assert "No claims yet" in page_text(at)
    assert not _elements(at, "download_button")
    assert other["employee_id"] != 1

    me = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(me, "My Claims")
    by_label(me.selectbox, "Claim").set_value(PENDING_ID)
    me.run()
    assert "⬇️ Download Invoice PDF" in [d.proto.label for d in _elements(me, "download_button")]


# =====================================================================
# 3. Employee sidebar renders as HTML (no raw markup), values escaped
# =====================================================================

def _sidebar_card(at):
    cards = [m.value for m in at.sidebar.markdown if "sidebar-user-card" in str(m.value)]
    assert len(cards) == 1
    return cards[0]


def test_employee_sidebar_card_is_single_html_block(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    card = _sidebar_card(at)
    # no blank line and no indented line -> CommonMark cannot turn it into a code block
    assert "\n\n" not in card and not [l for l in card.splitlines() if l.startswith("    ")]
    for expected in ("John Doe", "john.doe", "EMP-1001", "₹ 3,320.00", "Employee"):
        assert expected in card
    assert not list(at.sidebar.code)  # nothing rendered as a code block


def test_admin_sidebar_card_is_single_html_block(app_env):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    card = _sidebar_card(at)
    assert "\n\n" not in card and not [l for l in card.splitlines() if l.startswith("    ")]
    assert "Administrator" in card


def test_sidebar_values_are_escaped(app_env):
    payload = '<img src=x onerror="alert(1)">'
    _register(app_env.db, "evil.name", payload)
    at = ui_login(new_app(), "evil.name", "Secure@2026!", "Employee")
    card = _sidebar_card(at)
    assert payload not in card and "&lt;img" in card


# =====================================================================
# 4/5. Decision panel + mandatory rejection reason
# =====================================================================

def test_backend_rejects_empty_rejection_reason(app_env):
    before = fetch_one("SELECT * FROM expense_claims WHERE id=?", (PENDING_ID,), db_path=app_env.db)
    for reason in ("", "   ", None):
        with pytest.raises(RejectionReasonRequiredError):
            update_claim_status(PENDING_ID, "Rejected", 1, reason, db_path=app_env.db)
    assert fetch_one("SELECT * FROM expense_claims WHERE id=?", (PENDING_ID,), db_path=app_env.db) == before


def test_ui_reject_without_reason_is_refused(app_env):
    at = _open_admin_review(PENDING_ID)
    assert by_label(at.text_input, "Decision remarks").value == ""  # no pre-filled reason
    by_label(at.button, "Reject").click()
    at.run()
    assert any("rejection reason is required" in e.value for e in at.error)
    c = fetch_one("SELECT status, reviewed_by FROM expense_claims WHERE id=?", (PENDING_ID,), db_path=app_env.db)
    assert c == {"status": "Pending", "reviewed_by": None}
    assert {"Approve", "Reject", "Manual Review"} <= {b.label for b in at.button}  # still open


def test_rejection_saved_with_reviewer_and_timestamp(app_env):
    at = _open_admin_review(PENDING_ID)
    by_label(at.text_input, "Decision remarks").input("  Receipt is not itemised  ")
    by_label(at.button, "Reject").click()
    at.run()
    c = fetch_one("SELECT * FROM expense_claims WHERE id=?", (PENDING_ID,), db_path=app_env.db)
    assert c["status"] == "Rejected" and c["admin_remarks"] == "Receipt is not itemised"
    assert c["reviewed_by"] == 1 and c["reviewed_at"]


def test_employee_sees_rejection_status_reason_and_date(app_env):
    update_claim_status(PENDING_ID, "Rejected", 1, "Boarding pass missing", db_path=app_env.db)
    reviewed_at = fetch_one("SELECT reviewed_at FROM expense_claims WHERE id=?", (PENDING_ID,), db_path=app_env.db)["reviewed_at"]

    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "My Claims")
    by_label(at.selectbox, "Claim").set_value(PENDING_ID)
    at.run()
    text = page_text(at)
    assert "REJECTED" in text and "Boarding pass missing" in text
    assert "Decision Date" in text and f"{reviewed_at} (UTC)" in text
    assert not {"Approve", "Reject", "Manual Review"} & {b.label for b in at.button}

    ui_nav(at, "Claim History")
    df = at.dataframe[0].value
    row = df[df["Claim Ref"] == "CLM-2026-0002"].iloc[0]
    assert row["Status"] == "Rejected" and row["Remarks / Rejection Reason"] == "Boarding pass missing"
    assert row["Decision Date (UTC)"] == str(reviewed_at)


def test_other_employee_cannot_see_rejection_reason(app_env):
    update_claim_status(PENDING_ID, "Rejected", 1, "Confidential reason XYZ", db_path=app_env.db)
    _register(app_env.db, "other.emp")
    at = ui_login(new_app(), "other.emp", "Secure@2026!", "Employee")
    for page in ("My Claims", "Claim History", "Employee Dashboard"):
        ui_nav(at, page)
        assert "Confidential reason XYZ" not in page_text(at), page
        for df in at.dataframe:
            assert "Confidential reason XYZ" not in df.value.to_string()


def test_admin_upload_button_hidden_on_review_page(app_env):
    at = _open_admin_review(PENDING_ID)
    assert "Audit Another Invoice" not in {b.label for b in at.button}


# =====================================================================
# Invoice details page - manual entry, no fabricated OCR
# =====================================================================

def test_details_page_has_no_fabricated_ocr_values(app_env):
    """A valid invoice that prints no number, date, vendor or currency: those stay empty."""
    data = document_image(["TAX INVOICE", "Item   Qty 2   590.00", "Grand Total 1,180.00"])
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at, "r.png", data)
    assert at.session_state["current_page"] == "Extracted Details"
    text = page_text(at)
    for fake in ("Enterprise Vendor", "processed successfully", "-1042"):
        assert fake not in text, fake
    assert by_label(at.text_input, "Vendor Name *").value == ""
    assert by_label(at.text_input, "Invoice Number *").value == ""
    assert by_label(at.date_input, "Invoice Date *").value is None
    assert by_label(at.selectbox, "Expense Category *").value is None
    assert by_label(at.selectbox, "Currency *").value is None
    assert by_label(at.number_input, "Claim Amount (₹) *").value == 1180.0
    by_label(at.button, "Run Audit").click()
    at.run()
    assert at.error
    assert fetch_one("SELECT COUNT(*) n FROM expense_claims", db_path=app_env.db)["n"] == 2


# =====================================================================
# 6. Currency, seed balance, demo invoices, budget management
# =====================================================================

def test_seed_data_is_inr_and_balance_consistent(app_env):
    assert {r["currency"] for r in execute_query("SELECT currency FROM expense_claims", db_path=app_env.db)} == {"INR"}
    emp = fetch_one("SELECT monthly_budget, current_balance FROM employees WHERE id=1", db_path=app_env.db)
    approved = fetch_one("SELECT SUM(amount) s FROM expense_claims WHERE employee_id=1 AND status='Approved'",
                         db_path=app_env.db)["s"]
    assert emp["current_balance"] == emp["monthly_budget"] - approved == 3320.0


def test_seed_demo_invoice_files_exist_and_match_records(app_env):
    for claim in execute_query("SELECT * FROM expense_claims", db_path=app_env.db):
        f = app_env.uploads / claim["invoice_path"]
        assert f.is_file(), claim["invoice_path"]
        data = f.read_bytes()
        assert data.startswith(b"%PDF-") and b"SAMPLE INVOICE" in data
        assert claim["invoice_file_size"] == len(data)
        assert claim["invoice_path"] in DEMO_INVOICES


def test_new_claims_are_stored_in_inr(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    claim = _submit_claim_via_ui(at)
    assert claim["currency"] == "INR"


@pytest.mark.parametrize("role,creds,pages", [
    ("Admin", SEED_ADMIN, ADMIN_NAV_LABELS),
    ("Employee", SEED_EMPLOYEE, EMPLOYEE_NAV_LABELS),
])
def test_no_dollar_or_usd_in_rendered_pages(app_env, role, creds, pages):
    at = ui_login(new_app(), *creds, role)
    for page in pages:
        ui_nav(at, page)
        visible = [str(m.value) for m in at.markdown if not str(m.value).startswith("<style>")]
        visible += [w.label for w in list(at.number_input) + list(at.text_input)]
        visible += [str(c.value) for c in at.caption]
        joined = "\n".join(visible)
        assert "$" not in joined and "USD" not in joined, page


def test_budget_management_shows_db_values_and_flags_mismatch(app_env):
    rows = {r["employee_code"]: r for r in budget_rows(db_path=app_env.db)}
    assert rows["EMP-1001"]["reconciled"] and rows["EMP-1001"]["approved_total"] == 180.0
    assert rows["EMP-1001"]["pending_total"] == 200.0

    with get_db_connection(app_env.db) as conn:  # simulate the legacy seed value
        conn.execute("UPDATE employees SET current_balance = 3120 WHERE id = 1")
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(at, "Budget Management")
    assert not at.exception
    text = page_text(at)
    assert "do not reconcile" in text and "EMP-1001" in text
    df = at.dataframe[0].value
    assert df[df["Employee ID"] == "EMP-1001"].iloc[0]["Reconciled"].startswith("No")
    # flagged only - never silently corrected
    assert fetch_one("SELECT current_balance b FROM employees WHERE id=1", db_path=app_env.db)["b"] == 3120


def test_budget_management_update_form(app_env):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(at, "Budget Management")
    by_label(at.number_input, "Monthly Budget (₹)").set_value(5000.0)
    by_label(at.number_input, "Available Balance (₹)").set_value(4820.0)
    by_label(at.button, "Save Budget").click()
    at.run()
    row = fetch_one("SELECT monthly_budget, current_balance FROM employees WHERE id=1", db_path=app_env.db)
    assert row == {"monthly_budget": 5000.0, "current_balance": 4820.0}
    assert fetch_one("SELECT COUNT(*) n FROM activity_logs WHERE action='BUDGET_UPDATED'", db_path=app_env.db)["n"] == 1


# =====================================================================
# 7. Security
# =====================================================================

def test_lockout_after_five_failed_attempts(temp_db):
    _register(temp_db, "lock.me", password="Correct@2026!")
    for _ in range(_config.MAX_FAILED_LOGIN_ATTEMPTS):
        ok, msg, _ = authenticate_user("lock.me", "Wrong@2026!", db_path=temp_db)
        assert not ok and msg == GENERIC_LOGIN_ERROR
    ok, msg, _ = authenticate_user("lock.me", "Correct@2026!", db_path=temp_db)
    assert not ok and "temporarily locked" in msg
    # the same account is locked via its email too (shared counter)
    ok, msg, _ = authenticate_user("LOCK.ME@company.com", "Correct@2026!", db_path=temp_db)
    assert not ok and "temporarily locked" in msg

    # lock expires
    with get_db_connection(temp_db) as conn:
        conn.execute("UPDATE login_attempts SET locked_until = '2000-01-01T00:00:00'")
    assert authenticate_user("lock.me", "Correct@2026!", db_path=temp_db)[0]


def test_lockout_for_unknown_identifier(temp_db):
    for _ in range(_config.MAX_FAILED_LOGIN_ATTEMPTS):
        assert authenticate_user("ghost.user", "Whatever@1", db_path=temp_db)[1] == GENERIC_LOGIN_ERROR
    assert "temporarily locked" in authenticate_user("ghost.user", "Whatever@1", db_path=temp_db)[1]


def test_successful_login_resets_failure_counter(temp_db):
    _register(temp_db, "reset.me", password="Correct@2026!")
    for _ in range(_config.MAX_FAILED_LOGIN_ATTEMPTS - 1):
        authenticate_user("reset.me", "Wrong@2026!", db_path=temp_db)
    assert authenticate_user("reset.me", "Correct@2026!", db_path=temp_db)[0]
    for _ in range(_config.MAX_FAILED_LOGIN_ATTEMPTS - 1):
        authenticate_user("reset.me", "Wrong@2026!", db_path=temp_db)
    assert authenticate_user("reset.me", "Correct@2026!", db_path=temp_db)[0]


def test_lockout_message_shown_in_login_ui(app_env):
    at = new_app()
    for _ in range(_config.MAX_FAILED_LOGIN_ATTEMPTS + 1):
        ui_login(at, "john.doe", "Wrong@2026!", "Employee")
    assert at.session_state["authenticated"] is False
    assert any("temporarily locked" in e.value for e in at.error)


@pytest.mark.parametrize("pw,ok", [
    ("Short1!", False), ("alllowercase1!", False), ("ALLUPPERCASE1!", False),
    ("NoDigits!!", False), ("NoSymbol123", False), (" Spaced@2026 ", False),
    ("Valid@2026", True),
])
def test_password_policy(temp_db, pw, ok):
    assert (validate_password_strength(pw) is None) == ok
    success, msg, _ = register_employee(
        username="pw.user", email="pw@company.com", password=pw, full_name="Pw User",
        department="Operations", designation="Analyst", created_by_admin_id=1, db_path=temp_db,
    )
    assert success == ok, msg


def test_deactivated_account_not_disclosed_on_wrong_password(temp_db):
    emp = _register(temp_db, "gone.emp", password="Correct@2026!")
    toggle_employee_status(emp["employee_id"], "Inactive", db_path=temp_db, actor_user_id=1)
    assert authenticate_user("gone.emp", "Wrong@2026!", db_path=temp_db)[1] == GENERIC_LOGIN_ERROR
    assert authenticate_user("nobody.here", "Wrong@2026!", db_path=temp_db)[1] == GENERIC_LOGIN_ERROR
    assert "deactivated" in authenticate_user("gone.emp", "Correct@2026!", db_path=temp_db)[1]


def test_case_insensitive_login_and_registration(temp_db):
    _register(temp_db, "mixed.case", email="Mixed.Case@Company.com", password="Correct@2026!")
    for ident in ("MIXED.CASE", "Mixed.Case", "mixed.case@company.com", "MIXED.CASE@COMPANY.COM"):
        assert authenticate_user(ident, "Correct@2026!", db_path=temp_db)[0], ident
    ok, msg, _ = register_employee(username="Mixed.CASE", email="new@company.com", password="Correct@2026!",
                                   full_name="Dup User", department="Operations", designation="A",
                                   created_by_admin_id=1, db_path=temp_db)
    assert not ok and "already taken" in msg
    ok, msg, _ = register_employee(username="another.one", email="MIXED.case@company.COM", password="Correct@2026!",
                                   full_name="Dup User", department="Operations", designation="A",
                                   created_by_admin_id=1, db_path=temp_db)
    assert not ok and "already registered" in msg


def test_nocase_unique_index_enforced_in_db(temp_db):
    with pytest.raises(sqlite3.IntegrityError):
        with get_db_connection(temp_db) as conn:
            conn.execute("INSERT INTO users (username, email, password_hash, role) VALUES ('ADMIN', 'x@y.z', 'h', 'employee')")


@pytest.mark.parametrize("name,fmt", [("photo.jpg", "PNG"), ("photo.jpeg", "PNG"), ("scan.png", "JPEG")])
def test_extension_content_mismatch_rejected(name, fmt):
    ok, err, _ = validate_invoice_file(_Upload(name, png_bytes(fmt)))
    assert not ok and "does not match" in err


def test_non_pdf_named_pdf_rejected():
    ok, err, _ = validate_invoice_file(_Upload("x.pdf", png_bytes("PNG")))
    assert not ok and "PDF" in err


def test_decompression_bomb_rejected():
    buf = io.BytesIO()
    Image.new("1", (9000, 9000)).save(buf, format="PNG")  # 81 MP, tiny file
    data = buf.getvalue()
    assert len(data) < 1024 * 1024
    ok, err, _ = validate_invoice_file(_Upload("bomb.png", data))
    assert not ok and "too large" in err


def test_valid_files_still_accepted():
    for name, fmt, mime in [("a.png", "PNG", "image/png"), ("a.jpg", "JPEG", "image/jpeg")]:
        ok, err, meta = validate_invoice_file(_Upload(name, png_bytes(fmt)))
        assert ok, err
        assert meta["mime_type"] == mime
    assert validate_invoice_file(_Upload("a.pdf", b"%PDF-1.4\n%%EOF"))[0]


def test_orphan_cleanup_removes_only_old_unreferenced_generated_files(temp_db, tmp_path):
    uploads = tmp_path / "up"
    uploads.mkdir()
    old = time.time() - 48 * 3600

    def mk(name, age=old):
        p = uploads / name
        p.write_bytes(b"x")
        os.utime(p, (age, age))
        return p

    orphan_old = mk("CLM-202611_0123456789.png")
    orphan_new = mk("CLM-202611_abcdefabcd.png", time.time())
    referenced = mk("CLM-202611_fedcba9876.jpg")
    foreign = mk("my_notes.png")
    demo = mk("demo_invoice_delta.pdf")
    keep = mk(".gitkeep")
    owner = _register(temp_db, "c.emp")
    create_claim_record(owner["employee_id"], "Miscellaneous", 10.0,
                        date.today(), "V", "", referenced.name, "r.jpg", 1, "image/jpeg", db_path=temp_db)

    removed = cleanup_orphaned_uploads(max_age_hours=24, uploads_dir=uploads, db_path=temp_db)
    assert removed == [orphan_old.name]
    assert not orphan_old.exists()
    for p in (orphan_new, referenced, foreign, demo, keep):
        assert p.exists(), p.name


def test_negative_balance_blocked_by_database(temp_db):
    emp = _register(temp_db, "neg.emp")
    with pytest.raises(sqlite3.DatabaseError, match="cannot be negative"):
        with get_db_connection(temp_db) as conn:
            conn.execute("UPDATE employees SET current_balance = -1 WHERE id = ?", (emp["employee_id"],))
    with pytest.raises(sqlite3.DatabaseError, match="cannot be negative"):
        with get_db_connection(temp_db) as conn:
            conn.execute("UPDATE employees SET monthly_budget = -5 WHERE id = ?", (emp["employee_id"],))
    assert fetch_one("SELECT current_balance b FROM employees WHERE id=?", (emp["employee_id"],), db_path=temp_db)["b"] == 2500.0


def test_migrations_on_legacy_db_backup_and_idempotent(tmp_path):
    db = tmp_path / "legacy.db"
    schema = (Path(_config.PROJECT_ROOT) / "database" / "schema.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(db)
    conn.executescript(schema)
    conn.execute("INSERT INTO users (username, email, password_hash, role) VALUES ('legacy', 'l@x.y', 'h', 'admin')")
    conn.commit()
    conn.close()
    assert get_schema_version(db) == 0

    assert apply_migrations(db, backup_existing=True) == list(range(1, LATEST_VERSION + 1))
    backups = list((tmp_path / "backups").glob("legacy.pre-migration-v0.*.db"))
    assert len(backups) == 1
    b = sqlite3.connect(backups[0])
    assert b.execute("SELECT username FROM users").fetchall() == [("legacy",)]
    assert b.execute("PRAGMA user_version").fetchone()[0] == 0
    b.close()

    assert get_schema_version(db) == LATEST_VERSION
    assert apply_migrations(db, backup_existing=True) == []  # idempotent, no second backup
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1
    assert fetch_one("SELECT username FROM users", db_path=db)["username"] == "legacy"


def test_init_without_env_credentials_generates_password(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(_config, "DEFAULT_ADMIN_PASSWORD", None)
    monkeypatch.setattr(_config, "DEMO_EMPLOYEE_PASSWORD", None)
    monkeypatch.setattr(_config, "UPLOADS_DIR", tmp_path / "uploads")
    db = tmp_path / "fresh.db"
    init_db(db_path=db, seed_sample_data=True)
    out = capsys.readouterr().out
    generated = {}
    for line in out.splitlines():
        if "Generated initial password for" in line:
            account = line.split("'")[1]
            generated[account] = line.rsplit(": ", 1)[1].strip()
    assert set(generated) == {"admin", "john.doe"}
    assert all(validate_password_strength(p) is None for p in generated.values())
    assert authenticate_user("admin", generated["admin"], db_path=db)[0]
    assert not authenticate_user("admin", "Admin@Audit2026!", db_path=db)[0]  # old hard-coded value gone


def test_no_hardcoded_default_passwords_in_source():
    root = Path(_config.PROJECT_ROOT)
    for rel in ("config.py", "database/db_connection.py", "authentication/auth_service.py",
                "authentication/login.py", "README.md"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "Admin@Audit2026!" not in text and "Employee@2026!" not in text, rel


# =====================================================================
# Maintenance tool
# =====================================================================

def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _legacy_state(db):
    with get_db_connection(db) as conn:
        conn.execute("UPDATE expense_claims SET currency = 'USD'")
        conn.execute("UPDATE employees SET current_balance = 3120 WHERE id = 1")


def test_maintenance_check_is_read_only(app_env):
    _legacy_state(app_env.db)
    (app_env.uploads / "demo_invoice_jetbrains.pdf").unlink()
    before = _sha(app_env.db)
    report = maintenance.check(app_env.db, app_env.uploads)
    assert _sha(app_env.db) == before
    assert len(report["currency_mismatches"]) == 2
    john = [b for b in report["balances"] if b["employee_code"] == "EMP-1001"][0]
    assert not john["reconciled"] and john["expected_balance"] == 3320.0
    assert [c["invoice_path"] for c in report["missing_invoice_files"]] == ["demo_invoice_jetbrains.pdf"]
    assert report["negative_balances"] == []
    assert not (app_env.db.parent / "backups").exists()


def test_maintenance_corrections_are_backed_up_and_logged(app_env):
    _legacy_state(app_env.db)
    (app_env.uploads / "demo_invoice_jetbrains.pdf").unlink()

    assert maintenance.fix_currency(app_env.db) == 2
    assert {r["currency"] for r in execute_query("SELECT currency FROM expense_claims", db_path=app_env.db)} == {"INR"}

    with pytest.raises(ValueError):
        maintenance.reconcile(app_env.db, [])  # must name employees explicitly
    changes = maintenance.reconcile(app_env.db, ["EMP-1001"])
    assert changes == [{"employee_code": "EMP-1001", "old": 3120.0, "new": 3320.0}]
    assert maintenance.reconcile(app_env.db, ["EMP-1001"]) == []  # idempotent

    assert maintenance.create_demo_invoices(app_env.db, app_env.uploads) == ["demo_invoice_jetbrains.pdf"]
    assert maintenance.create_demo_invoices(app_env.db, app_env.uploads) == []  # never overwrites

    backups = sorted(p.name for p in (app_env.db.parent / "backups").glob("*.db"))
    assert any("pre-fix-currency" in b for b in backups) and any("pre-reconcile" in b for b in backups)
    actions = {r["action"] for r in execute_query("SELECT action FROM activity_logs", db_path=app_env.db)}
    assert {"MAINTENANCE_CURRENCY", "MAINTENANCE_RECONCILE"} <= actions
    report = maintenance.check(app_env.db, app_env.uploads)
    assert not report["currency_mismatches"] and not report["missing_invoice_files"]
    assert all(b["reconciled"] for b in report["balances"])


# =====================================================================
# 8. Dashboard KPIs from real data
# =====================================================================

def _kpi_value(at, label):
    for m in at.markdown:
        v = str(m.value)
        if f'<div class="kpi-label">{label}</div>' in v:
            return v.split('<div class="kpi-value">', 1)[1].split("</div>", 1)[0]
    raise AssertionError(f"KPI {label!r} not found")


def test_admin_kpis_match_database(app_env):
    _register(app_env.db, "kpi.one")
    emp2 = _register(app_env.db, "kpi.two")
    toggle_employee_status(emp2["employee_id"], "Inactive", db_path=app_env.db, actor_user_id=1)
    update_claim_status(PENDING_ID, "Rejected", 1, "Not eligible", db_path=app_env.db)

    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    db = app_env.db
    n = lambda sql: fetch_one(sql, db_path=db)["n"]
    assert _kpi_value(at, "Total Employees") == str(n("SELECT COUNT(*) n FROM employees")) == "3"
    assert "2 active" in page_text(at)
    assert _kpi_value(at, "Total Claims") == str(n("SELECT COUNT(*) n FROM expense_claims"))
    assert _kpi_value(at, "Approved") == str(n("SELECT COUNT(*) n FROM expense_claims WHERE status='Approved'"))
    assert _kpi_value(at, "Rejected") == str(n("SELECT COUNT(*) n FROM expense_claims WHERE status='Rejected'")) == "1"
    assert _kpi_value(at, "Manual Review") == str(
        n("SELECT COUNT(*) n FROM expense_claims WHERE status IN ('Pending','Under Review')")) == "0"


def test_employee_dashboard_kpis_are_own_data(app_env):
    _register(app_env.db, "kpi.other")
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    assert _kpi_value(at, "Total Claims") == "2"
    with pytest.raises(AssertionError):
        _kpi_value(at, "Total Employees")  # admin-only KPI
