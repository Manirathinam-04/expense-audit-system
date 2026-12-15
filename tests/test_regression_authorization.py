"""
Regression tests - BUG 2 (budget assignment), BUG 4 (deactivated accounts, service level)
and BUG 6 (backend role guards on admin operations). Uses the isolated temp_db fixture.
"""

from datetime import date

import pytest

from authentication.auth_service import register_employee
from authentication.authorization import (
    AuthorizationError,
    require_admin,
    resolve_claimant_employee_id,
    validate_session_user,
)
from config import DEFAULT_EMPLOYEE_MONTHLY_BUDGET
from database.db_connection import get_db_connection, fetch_one
from database.models import (
    get_employee_by_id,
    update_employee_details,
    update_employee_budget,
    toggle_employee_status,
    update_claim_status,
    create_claim_record,
    submit_expense_claim,
)

ADMIN_ID = 1


def _employee(db, username="emp.one", budget=3000.0, by_admin=True):
    ok, msg, emp = register_employee(
        username=username, email=f"{username}@company.com", password="Employee@2026!",
        full_name=f"User {username}", department="Operations", designation="Ops",
        monthly_budget=budget, created_by_admin_id=ADMIN_ID if by_admin else None, db_path=db,
    )
    assert ok, msg
    return emp


def _claim_kwargs(**extra):
    base = dict(category="Miscellaneous", amount=50.0, expense_date=date.today(), merchant_name="Vendor",
                description="d", invoice_path="f.png", invoice_filename="f.png", invoice_file_size=1,
                invoice_mime_type="image/png",
                ocr_raw_text="TAX INVOICE\nInvoice No: T-1\nGSTIN: 33AABCN1234F1Z5\nGrand Total: 50.00",
                document_validation_status="GENUINE_INVOICE")
    base.update(extra)
    return base


# ---------------- BUG 2: budget assignment ----------------

def test_public_registration_gets_policy_budget(temp_db):
    emp = _employee(temp_db, "self.reg", budget=None, by_admin=False)
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["monthly_budget"] == DEFAULT_EMPLOYEE_MONTHLY_BUDGET
    assert row["current_balance"] == DEFAULT_EMPLOYEE_MONTHLY_BUDGET


def test_modified_registration_input_cannot_raise_budget(temp_db):
    emp = _employee(temp_db, "greedy.user", budget=25000.0, by_admin=False)
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["monthly_budget"] == DEFAULT_EMPLOYEE_MONTHLY_BUDGET
    assert row["current_balance"] == DEFAULT_EMPLOYEE_MONTHLY_BUDGET


def test_registration_with_forged_admin_id_is_refused(temp_db):
    first = _employee(temp_db, "regular.emp")
    ok, msg, payload = register_employee(
        username="forged.user", email="forged@company.com", password="Forged@2026!",
        full_name="Forged", department="Operations", designation="Ops",
        monthly_budget=25000.0, created_by_admin_id=first["user_id"], db_path=temp_db,
    )
    assert ok is False and payload is None and "Not authorized" in msg
    assert fetch_one("SELECT id FROM users WHERE username='forged.user'", db_path=temp_db) is None
    ok, _, _ = register_employee(
        username="ghost.user", email="ghost@company.com", password="Ghost@2026!",
        full_name="Ghost", department="Operations", designation="Ops",
        monthly_budget=25000.0, created_by_admin_id=4242, db_path=temp_db,
    )
    assert ok is False


def test_admin_can_assign_budget_at_onboarding(temp_db):
    emp = _employee(temp_db, "admin.onboarded", budget=4500.0)
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["monthly_budget"] == 4500.0 and row["current_balance"] == 4500.0


def test_admin_can_update_existing_budget(temp_db):
    emp = _employee(temp_db)
    update_employee_budget(emp["employee_id"], 6000.0, 5500.0, db_path=temp_db, actor_user_id=ADMIN_ID)
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["monthly_budget"] == 6000.0 and row["current_balance"] == 5500.0


def test_employee_cannot_modify_own_budget(temp_db):
    emp = _employee(temp_db)
    with pytest.raises(AuthorizationError):
        update_employee_budget(emp["employee_id"], 99999.0, 99999.0, db_path=temp_db, actor_user_id=emp["user_id"])
    with pytest.raises(AuthorizationError):
        update_employee_budget(emp["employee_id"], 99999.0, 99999.0, db_path=temp_db)  # no actor at all
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["monthly_budget"] == 3000.0 and row["current_balance"] == 3000.0


def test_budget_update_rejects_negative_values(temp_db):
    emp = _employee(temp_db)
    with pytest.raises(ValueError):
        update_employee_budget(emp["employee_id"], 100.0, -1.0, db_path=temp_db, actor_user_id=ADMIN_ID)


# ---------------- BUG 6: admin-only operations ----------------

def test_admin_guard_accepts_active_admin_only(temp_db):
    emp = _employee(temp_db)
    assert require_admin(ADMIN_ID, db_path=temp_db)["role"] == "admin"
    for actor in (emp["user_id"], None, 4242):
        with pytest.raises(AuthorizationError):
            require_admin(actor, db_path=temp_db)
    with get_db_connection(temp_db) as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (ADMIN_ID,))
    with pytest.raises(AuthorizationError):
        require_admin(ADMIN_ID, db_path=temp_db)


def test_employee_cannot_call_admin_operations_directly(temp_db):
    victim = _employee(temp_db, "victim.emp")
    attacker = _employee(temp_db, "attacker.emp")
    claim = create_claim_record(employee_id=victim["employee_id"], db_path=temp_db, **_claim_kwargs())

    with pytest.raises(AuthorizationError):
        update_employee_details(victim["employee_id"], "Hacked", "Operations", "x", None,
                                db_path=temp_db, actor_user_id=attacker["user_id"])
    with pytest.raises(AuthorizationError):
        toggle_employee_status(victim["employee_id"], "Inactive", db_path=temp_db, actor_user_id=attacker["user_id"])
    with pytest.raises(AuthorizationError):
        update_claim_status(claim["id"], "Approved", attacker["user_id"], db_path=temp_db)
    with pytest.raises(AuthorizationError):
        update_claim_status(claim["id"], "Approved", victim["user_id"], db_path=temp_db)  # own claim

    row = get_employee_by_id(victim["employee_id"], db_path=temp_db)
    assert row["full_name"] == "User victim.emp" and row["status"] == "Active"
    assert fetch_one("SELECT status FROM expense_claims WHERE id=?", (claim["id"],), db_path=temp_db)["status"] == "Pending"


def test_admin_operations_succeed_for_admin(temp_db):
    emp = _employee(temp_db)
    update_employee_details(emp["employee_id"], "Renamed", "Operations", "Lead", "1", db_path=temp_db, actor_user_id=ADMIN_ID)
    toggle_employee_status(emp["employee_id"], "Inactive", db_path=temp_db, actor_user_id=ADMIN_ID)
    toggle_employee_status(emp["employee_id"], "Active", db_path=temp_db, actor_user_id=ADMIN_ID)
    row = get_employee_by_id(emp["employee_id"], db_path=temp_db)
    assert row["full_name"] == "Renamed" and row["status"] == "Active"


# ---------------- BUG 1/4: claimant resolution & deactivated accounts ----------------

def test_employee_claim_always_filed_for_self(temp_db):
    a = _employee(temp_db, "emp.a")
    b = _employee(temp_db, "emp.b")
    assert resolve_claimant_employee_id(b["user_id"], b["employee_id"], db_path=temp_db) == b["employee_id"]
    with pytest.raises(AuthorizationError):
        submit_expense_claim(b["user_id"], a["employee_id"], db_path=temp_db, **_claim_kwargs())
    assert fetch_one("SELECT COUNT(*) n FROM expense_claims WHERE employee_id=?", (a["employee_id"],), db_path=temp_db)["n"] == 0
    rec = submit_expense_claim(b["user_id"], b["employee_id"], db_path=temp_db, **_claim_kwargs())
    assert fetch_one("SELECT employee_id FROM expense_claims WHERE id=?", (rec["id"],), db_path=temp_db)["employee_id"] == b["employee_id"]


def test_admin_cannot_file_claims(temp_db):
    """Phase 1 rule: administrators review claims; they never upload invoices or file claims
    (previously admins could file for active employees - intentionally removed)."""
    emp = _employee(temp_db)
    with pytest.raises(AuthorizationError, match="Only employees"):
        submit_expense_claim(ADMIN_ID, emp["employee_id"], db_path=temp_db, **_claim_kwargs())
    toggle_employee_status(emp["employee_id"], "Inactive", db_path=temp_db, actor_user_id=ADMIN_ID)
    with pytest.raises(AuthorizationError):
        submit_expense_claim(ADMIN_ID, emp["employee_id"], db_path=temp_db, **_claim_kwargs())
    with pytest.raises(AuthorizationError):
        submit_expense_claim(ADMIN_ID, 4242, db_path=temp_db, **_claim_kwargs())
    assert fetch_one("SELECT COUNT(*) n FROM expense_claims", db_path=temp_db)["n"] == 0


def test_deactivated_employee_cannot_submit_or_keep_session(temp_db):
    emp = _employee(temp_db)
    assert validate_session_user(emp["user_id"], "employee", db_path=temp_db) is None
    toggle_employee_status(emp["employee_id"], "Inactive", db_path=temp_db, actor_user_id=ADMIN_ID)
    assert validate_session_user(emp["user_id"], "employee", db_path=temp_db) is not None
    with pytest.raises(AuthorizationError):
        submit_expense_claim(emp["user_id"], emp["employee_id"], db_path=temp_db, **_claim_kwargs())
    assert fetch_one("SELECT COUNT(*) n FROM expense_claims WHERE employee_id=?", (emp["employee_id"],), db_path=temp_db)["n"] == 0


def test_session_with_changed_role_is_invalid(temp_db):
    emp = _employee(temp_db)
    assert validate_session_user(emp["user_id"], "admin", db_path=temp_db) is not None
    assert validate_session_user(4242, "employee", db_path=temp_db) is not None
