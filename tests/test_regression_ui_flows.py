"""
End-to-end regression tests that drive the real Streamlit app (app.py) through AppTest
against an isolated temp database (fixture `app_env`).

Covers BUG 1 (session leakage), BUG 2 (public budget), BUG 4 (deactivated sessions),
BUG 5 (HTML injection), BUG 6 (admin page guard), BUG 7 (username in URL) and the
admin / employee / security user flows.
"""

import pytest

from conftest import (
    SEED_ADMIN, SEED_EMPLOYEE, new_app, by_label, page_text,
    ui_login, ui_nav, ui_logout, ui_upload, png_bytes, pdf_bytes, goto, ui_fill_invoice,
)
from authentication.auth_service import register_employee
from database.db_connection import fetch_one, execute_query
from database.models import toggle_employee_status
from config import DEFAULT_EMPLOYEE_MONTHLY_BUDGET

USER_KEYS = {"user", "role", "employee"}


def _register(db, username, full_name="Employee Two", budget=2500.0):
    ok, msg, emp = register_employee(
        username=username, email=f"{username}@company.com", password="Secure@2026!",
        full_name=full_name, department="Operations", designation="Analyst",
        monthly_budget=budget, created_by_admin_id=1, db_path=db,
    )
    assert ok, msg
    return emp


def _claims_for(db, employee_id):
    return execute_query("SELECT * FROM expense_claims WHERE employee_id = ?", (employee_id,), db_path=db)


# =====================================================================
# BUG 1 - logout session leakage
# =====================================================================

def test_logout_wipes_draft_and_next_user_starts_clean(app_env):
    alice = _register(app_env.db, "alice.w", "Alice Wonder")
    at = ui_login(new_app(), "alice.w", "Secure@2026!", "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at, "alice_taxi.png")
    assert at.session_state["active_audit"]["employee_id"] == alice["employee_id"]
    stored = at.session_state["active_audit"]["stored_filename"]
    assert (app_env.uploads / stored).is_file()

    ui_logout(at)
    # every user-specific / workflow key is gone
    assert at.session_state["authenticated"] is False
    for key in ("active_audit", "current_page", "sidebar_nav_radio", "saved_user"):
        assert key not in at.session_state, key
    assert all(at.session_state[k] is None for k in USER_KEYS)
    # the never-submitted temporary upload was discarded
    assert not (app_env.uploads / stored).exists()

    # Employee B logs in through the SAME browser session
    ui_login(at, *SEED_EMPLOYEE, "Employee")
    goto(at, "Extracted Details")
    text = page_text(at)
    assert "Alice Wonder" not in text and "alice_taxi.png" not in text
    assert "No invoice is queued yet" in text
    assert not [b for b in at.button if b.label == "Run Audit"]
    ui_nav(at, "My Claims")
    assert "Alice" not in page_text(at)
    assert _claims_for(app_env.db, alice["employee_id"]) == []

    # B can still upload and submit their own claim normally
    ui_nav(at, "Upload Invoice")
    ui_upload(at, "john_lunch.png")
    ui_fill_invoice(at)
    by_label(at.button, "Run Audit").click()
    at.run()
    assert not at.exception
    john_claims = _claims_for(app_env.db, 1)
    assert len(john_claims) == 3  # 2 seeded + new
    assert _claims_for(app_env.db, alice["employee_id"]) == []


def test_stale_draft_from_other_user_is_discarded(app_env):
    alice = _register(app_env.db, "alice.w")
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    # Inject a stale draft owned by another user
    at.session_state["active_audit"] = {
        "owner_user_id": alice["user_id"], "employee_id": alice["employee_id"],
        "employee_name": "Alice", "stored_filename": "x.png", "original_filename": "x.png",
        "file_size": 1, "mime_type": "image/png",
    }
    goto(at, "Extracted Details")
    assert "No invoice is queued yet" in page_text(at)
    assert "active_audit" not in at.session_state


def test_injected_draft_with_foreign_employee_id_cannot_submit(app_env):
    alice = _register(app_env.db, "alice.w")
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at, "real.png")
    # Tamper: keep john as owner but point the draft at Alice's employee record
    at.session_state["active_audit"]["employee_id"] = alice["employee_id"]
    ui_fill_invoice(at)
    by_label(at.button, "Run Audit").click()
    at.run()
    assert any("Claim not submitted" in e.value for e in at.error)
    assert _claims_for(app_env.db, alice["employee_id"]) == []
    assert len(_claims_for(app_env.db, 1)) == 2  # nothing new for john either


# =====================================================================
# BUG 2 - public registration budget
# =====================================================================

def test_public_registration_form_has_no_budget_field_and_gets_policy_budget(app_env):
    at = new_app()
    at.run()
    assert not [n for n in at.number_input if "Budget" in n.label]
    for label, value in [
        ("Desired Username *", "new.joiner"), ("Work Email Address *", "nj@company.com"),
        ("Password *", "Joiner@2026!"), ("Confirm Password *", "Joiner@2026!"),
        ("Full Legal Name *", "New Joiner"), ("Designation / Title *", "Analyst"),
    ]:
        by_label(at.text_input, label).input(value)
    by_label(at.button, "Create Account →").click()
    at.run()
    assert any("Registration successful" in s.value for s in at.success)
    row = fetch_one(
        "SELECT e.monthly_budget, e.current_balance FROM employees e JOIN users u ON u.id = e.user_id "
        "WHERE u.username = 'new.joiner'", db_path=app_env.db)
    assert row == {"monthly_budget": DEFAULT_EMPLOYEE_MONTHLY_BUDGET, "current_balance": DEFAULT_EMPLOYEE_MONTHLY_BUDGET}
    assert ui_login(new_app(), "new.joiner", "Joiner@2026!", "Employee").session_state["authenticated"] is True


def test_employee_has_no_budget_controls(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    for page in ["Employee Dashboard", "Upload Invoice", "My Claims", "Claim History", "Profile / Settings"]:
        ui_nav(at, page)
        assert not [n for n in at.number_input if "Budget" in n.label or "Balance" in n.label], page


# =====================================================================
# BUG 4 - deactivated employee with a live session
# =====================================================================

def test_deactivated_employee_session_is_revoked(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    assert at.session_state["authenticated"] is True
    toggle_employee_status(1, "Inactive", db_path=app_env.db, actor_user_id=1)  # admin action

    ui_nav(at, "Upload Invoice")
    assert at.session_state["authenticated"] is False
    assert any(t.label == "Work Email or Username" for t in at.text_input)
    assert any("no longer active" in e.value for e in at.error)


def test_deactivated_employee_cannot_submit_pending_draft(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    ui_upload(at, "late.png")
    ui_fill_invoice(at)
    toggle_employee_status(1, "Inactive", db_path=app_env.db, actor_user_id=1)
    run_btn = [b for b in at.button if b.label == "Run Audit"]
    assert run_btn
    run_btn[0].click()
    at.run()
    assert at.session_state["authenticated"] is False
    assert len(_claims_for(app_env.db, 1)) == 2  # no new claim


def test_reactivated_employee_can_log_in_again(app_env):
    toggle_employee_status(1, "Inactive", db_path=app_env.db, actor_user_id=1)
    assert ui_login(new_app(), *SEED_EMPLOYEE, "Employee").session_state["authenticated"] is False
    toggle_employee_status(1, "Active", db_path=app_env.db, actor_user_id=1)
    assert ui_login(new_app(), *SEED_EMPLOYEE, "Employee").session_state["authenticated"] is True


# =====================================================================
# BUG 5 - stored HTML injection
# =====================================================================

PAYLOADS = [
    "<b>Bold Name</b>",
    '<a href="https://evil.example/login">Verify your account</a>',
    "<script>alert('x')</script>",
    '<img src=x onerror="alert(1)">',
    '<div onmouseover="alert(1)" style="position:fixed;inset:0">Overlay</div>',
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_malicious_full_name_rendered_as_text(app_env, payload):
    emp = _register(app_env.db, "inj.user", payload)

    # Admin views the employee in Employee Management
    admin = ui_login(new_app(), *SEED_ADMIN, "Admin")
    ui_nav(admin, "Employees")
    sel = admin.selectbox(key="select_emp_for_edit")
    sel.select_index([i for i, o in enumerate(sel.options) if emp["employee_code"] in o][0])
    admin.run()
    text = page_text(admin)
    assert payload not in text
    assert "&lt;" in text  # shown as escaped text instead

    # Employee's own dashboard header and upload page
    me = ui_login(new_app(), "inj.user", "Secure@2026!", "Employee")
    assert payload not in page_text(me)
    ui_nav(me, "Upload Invoice")
    assert payload not in page_text(me)


def test_malicious_invoice_filename_escaped_in_preview(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    ui_nav(at, "Upload Invoice")
    evil = '<img src=x onerror=alert(1)>.png'
    ui_upload(at, evil, png_bytes(), "image/png")
    assert at.session_state["current_page"] == "Extracted Details"
    assert "<img src=x onerror=alert(1)>" not in page_text(at)


# =====================================================================
# BUG 6 - admin page guard independent of the router
# =====================================================================

def test_employee_management_render_refuses_non_admin(app_env):
    from streamlit.testing.v1 import AppTest

    def page():
        from modules.employee_management import render_employee_management
        render_employee_management({"id": 2, "username": "john.doe", "email": "j", "role": "admin"})  # forged role

    at = AppTest.from_function(page)
    at.run()
    assert any("Access denied" in e.value for e in at.error)
    assert "Employee Governance" not in page_text(at)


def test_employee_cannot_open_admin_pages_or_decide_claims(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    at.session_state["current_page"] = "Employee Management"
    at.run()
    assert "Employee Governance" not in page_text(at)
    assert not any("Employees" in o for o in at.radio(key="sidebar_nav_radio").options)
    ui_nav(at, "My Claims")
    assert not {"Approve", "Reject", "Manual Review"} & {b.label for b in at.button}


# =====================================================================
# BUG 7 - username in URL
# =====================================================================

def test_login_never_puts_username_in_url(app_env):
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    assert at.session_state["authenticated"] is True
    assert "user" not in at.query_params
    assert not [c for c in at.checkbox if "Remember" in c.label]


def test_legacy_username_query_param_is_ignored_and_removed(app_env):
    at = new_app()
    at.query_params["user"] = "john.doe"
    at.run()
    assert "user" not in at.query_params
    assert by_label(at.text_input, "Work Email or Username").value == ""


# =====================================================================
# USER FLOWS
# =====================================================================

def test_admin_flow_end_to_end(app_env):
    at = ui_login(new_app(), *SEED_ADMIN, "Admin")
    assert "Executive Dashboard" in page_text(at)

    # create employee with an admin-assigned budget
    ui_nav(at, "Employees")
    for label, value in [("Username *", "sarah.c"), ("Corporate Email *", "sarah@company.com"),
                         ("Initial Password *", "Sarah@2026!"), ("Full Legal Name *", "Sarah Connor"),
                         ("Designation / Title *", "QA Lead")]:
        by_label(at.text_input, label).input(value)
    by_label(at.number_input, "Monthly Reimbursement Budget (₹) *").set_value(4000.0)
    by_label(at.button, "Provision Employee Account →").click()
    at.run()
    sarah = fetch_one("SELECT e.* FROM employees e JOIN users u ON u.id=e.user_id WHERE u.username='sarah.c'", db_path=app_env.db)
    assert sarah["monthly_budget"] == 4000.0 and sarah["current_balance"] == 4000.0

    # edit details + budget of the selected employee
    sel = at.selectbox(key="select_emp_for_edit")
    sel.select_index([i for i, o in enumerate(sel.options) if sarah["employee_code"] in o][0])
    at.run()
    by_label(at.text_input, "Designation").input("Head of QA")
    by_label(at.button, "Save Profile Changes").click()
    at.run()
    by_label(at.number_input, "Monthly Budget Limit (₹)").set_value(5000.0)
    by_label(at.number_input, "Current Available Balance (₹)").set_value(4800.0)
    by_label(at.button, "Update Budget & Balance").click()
    at.run()
    row = fetch_one("SELECT * FROM employees WHERE id=?", (sarah["id"],), db_path=app_env.db)
    assert row["designation"] == "Head of QA" and row["monthly_budget"] == 5000.0 and row["current_balance"] == 4800.0

    # deactivate / reactivate
    by_label(at.button, "🔴 Deactivate Account").click()
    at.run()
    assert fetch_one("SELECT status FROM employees WHERE id=?", (sarah["id"],), db_path=app_env.db)["status"] == "Inactive"
    by_label(at.button, "🟢 Activate Account").click()
    at.run()
    assert fetch_one("SELECT status FROM employees WHERE id=?", (sarah["id"],), db_path=app_env.db)["status"] == "Active"

    # view claims, approve one, reject another, refused over-budget approval
    ui_nav(at, "Audit Review Queue")
    pending = fetch_one("SELECT id, amount FROM expense_claims WHERE status='Pending'", db_path=app_env.db)
    by_label(at.selectbox, "Review claim").set_value(pending["id"])
    at.run()
    before = fetch_one("SELECT current_balance b FROM employees WHERE id=1", db_path=app_env.db)["b"]
    by_label(at.button, "Approve").click()
    at.run()
    assert fetch_one("SELECT status FROM expense_claims WHERE id=?", (pending["id"],), db_path=app_env.db)["status"] == "Approved"
    assert fetch_one("SELECT current_balance b FROM employees WHERE id=1", db_path=app_env.db)["b"] == before - pending["amount"]
    # Approved is a final decision: the decision buttons are no longer offered
    assert not {"Approve", "Manual Review", "Reject"} & {b.label for b in at.button}

    from database.models import create_claim_record
    from datetime import date
    to_reject = create_claim_record(1, "Miscellaneous", 50.0, date.today(), "Snacks", "", "f.png", "f.png", 1,
                                    "image/png", db_path=app_env.db)
    at.run()  # refresh the page so the new claim appears in the review list
    by_label(at.selectbox, "Review claim").set_value(to_reject["id"])
    at.run()
    balance_before_reject = fetch_one("SELECT current_balance b FROM employees WHERE id=1", db_path=app_env.db)["b"]
    by_label(at.text_input, "Decision remarks").input("Personal expense, not reimbursable")
    by_label(at.button, "Reject").click()
    at.run()
    assert fetch_one("SELECT status FROM expense_claims WHERE id=?", (to_reject["id"],), db_path=app_env.db)["status"] == "Rejected"
    assert fetch_one("SELECT current_balance b FROM employees WHERE id=1", db_path=app_env.db)["b"] == balance_before_reject
    big = create_claim_record(1, "Miscellaneous", 99999.0, date.today(), "Huge", "", "f.png", "f.png", 1,
                              "image/png", db_path=app_env.db)
    at.run()  # refresh the page so the new claim appears in the review list
    by_label(at.selectbox, "Review claim").set_value(big["id"])
    at.run()
    by_label(at.button, "Approve").click()
    at.run()
    assert any("exceeds the available balance" in e.value for e in at.error)
    assert fetch_one("SELECT status FROM expense_claims WHERE id=?", (big["id"],), db_path=app_env.db)["status"] == "Pending"
    assert not at.exception

    ui_logout(at)
    assert at.session_state["authenticated"] is False


def test_employee_flow_end_to_end(app_env):
    _register(app_env.db, "other.emp", "Other Person")
    at = ui_login(new_app(), *SEED_EMPLOYEE, "Employee")
    text = page_text(at)
    assert "Employee Dashboard" in text and "₹ 3,320.00" in text  # balance from DB

    ui_nav(at, "Upload Invoice")
    ui_upload(at, "hotel.pdf", pdf_bytes(), "application/pdf")
    by_label(at.text_input, "Invoice Number *").input("HB-7781")
    by_label(at.text_input, "Vendor Name *").input("Hotel Blue")
    by_label(at.number_input, "Claim Amount (₹) *").set_value(400.0)
    by_label(at.button, "Run Audit").click()
    at.run()
    assert not at.exception
    claim = fetch_one("SELECT * FROM expense_claims ORDER BY id DESC LIMIT 1", db_path=app_env.db)
    assert claim["employee_id"] == 1 and claim["status"] == "Pending" and claim["merchant_name"] == "Hotel Blue"
    assert (app_env.uploads / claim["invoice_path"]).is_file()

    ui_nav(at, "My Claims")
    opts = by_label(at.selectbox, "Claim").options
    assert any(claim["claim_reference"] in o for o in opts)
    assert "Claim Status" in page_text(at)
    assert "Other Person" not in page_text(at)

    ui_logout(at)
    assert at.session_state["authenticated"] is False


def test_logged_out_user_cannot_access_protected_pages(app_env):
    for page in ["Dashboard", "Employee Management", "Audit Results", "Upload Invoice", "Extracted Details", "Settings"]:
        at = new_app()
        at.session_state["current_page"] = page
        at.run()
        assert any(t.label == "Work Email or Username" for t in at.text_input), page
        assert "Employee Governance" not in page_text(at)
