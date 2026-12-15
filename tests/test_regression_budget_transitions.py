"""
Regression tests - BUG 3: claim status transitions and employee balance integrity.
All tests use the isolated temp_db fixture (seeded admin has user id 1).
"""

import sqlite3
import threading
from datetime import date

import pytest

from authentication.auth_service import register_employee
from authentication.authorization import AuthorizationError
from database.db_connection import get_db_connection, fetch_one
from database.models import (
    create_claim_record,
    update_claim_status,
    get_claim_by_id,
    get_employee_by_id,
    ClaimUpdateError,
    InsufficientBudgetError,
)

ADMIN_ID = 1


def _employee_with_balance(db, balance, username="bal.user"):
    ok, msg, emp = register_employee(
        username=username, email=f"{username}@company.com", password="Balance@2026!",
        full_name="Balance User", department="Operations", designation="Ops",
        monthly_budget=max(balance, 1.0), created_by_admin_id=ADMIN_ID, db_path=db,
    )
    assert ok, msg
    with get_db_connection(db) as conn:
        conn.execute("UPDATE employees SET current_balance = ? WHERE id = ?", (balance, emp["employee_id"]))
    return emp


def _claim(db, employee_id, amount):
    return create_claim_record(
        employee_id=employee_id, category="Miscellaneous", amount=amount, expense_date=date.today(),
        merchant_name="Vendor", description="test", invoice_path="f.png", invoice_filename="f.png",
        invoice_file_size=1, invoice_mime_type="image/png", db_path=db,
    )


def _balance(db, emp):
    return float(get_employee_by_id(emp["employee_id"], db_path=db)["current_balance"])


def _status(db, claim):
    return get_claim_by_id(claim["id"], db_path=db)["status"]


def test_A_approval_rejected_when_amount_exceeds_balance(temp_db):
    emp = _employee_with_balance(temp_db, 100.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    with pytest.raises(InsufficientBudgetError):
        update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db)
    assert _balance(temp_db, emp) == 100.0
    assert _status(temp_db, claim) == "Pending"


def test_B_approval_within_balance_deducts(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    assert update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db) is True
    assert _balance(temp_db, emp) == 200.0
    c = get_claim_by_id(claim["id"], db_path=temp_db)
    assert c["status"] == "Approved" and c["reviewed_by"] == ADMIN_ID and c["reviewed_at"]


def test_C_approve_then_reject_restores_exact_balance(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db)
    update_claim_status(claim["id"], "Rejected", ADMIN_ID, "Not eligible", db_path=temp_db)
    assert _balance(temp_db, emp) == 500.0
    assert get_claim_by_id(claim["id"], db_path=temp_db)["admin_remarks"] == "Not eligible"


def test_D_reject_twice_no_duplicate_refund(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db)
    update_claim_status(claim["id"], "Rejected", ADMIN_ID, "Duplicate receipt", db_path=temp_db)
    update_claim_status(claim["id"], "Rejected", ADMIN_ID, "Duplicate receipt", db_path=temp_db)
    update_claim_status(claim["id"], "Pending", ADMIN_ID, db_path=temp_db)
    assert _balance(temp_db, emp) == 500.0


def test_E_approve_twice_no_duplicate_deduction(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db)
    update_claim_status(claim["id"], "Approved", ADMIN_ID, "updated remark", db_path=temp_db)
    assert _balance(temp_db, emp) == 200.0
    assert get_claim_by_id(claim["id"], db_path=temp_db)["admin_remarks"] == "updated remark"


def test_F_failed_update_leaves_status_and_balance_consistent(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)

    # 1) Invalid status value
    with pytest.raises(ClaimUpdateError):
        update_claim_status(claim["id"], "Paid", ADMIN_ID, db_path=temp_db)
    # 2) Unauthorized actor (the employee themselves)
    with pytest.raises(AuthorizationError):
        update_claim_status(claim["id"], "Approved", emp["user_id"], db_path=temp_db)
    # 3) Failure in the middle of the transaction (audit-log insert aborts after the
    #    balance and claim rows were already updated) -> everything must roll back.
    with get_db_connection(temp_db) as conn:
        conn.execute(
            "CREATE TRIGGER fail_log BEFORE INSERT ON activity_logs "
            "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;"
        )
    with pytest.raises(sqlite3.DatabaseError):
        update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db)

    assert _status(temp_db, claim) == "Pending"
    assert _balance(temp_db, emp) == 500.0
    assert get_claim_by_id(claim["id"], db_path=temp_db)["reviewed_by"] is None


def test_exact_balance_approval_reaches_zero_never_negative(temp_db):
    emp = _employee_with_balance(temp_db, 300.0)
    c1 = _claim(temp_db, emp["employee_id"], 300.0)
    c2 = _claim(temp_db, emp["employee_id"], 0.01)
    update_claim_status(c1["id"], "Approved", ADMIN_ID, db_path=temp_db)
    assert _balance(temp_db, emp) == 0.0
    with pytest.raises(InsufficientBudgetError):
        update_claim_status(c2["id"], "Approved", ADMIN_ID, db_path=temp_db)
    assert _balance(temp_db, emp) == 0.0


def test_concurrent_approvals_deduct_once(temp_db):
    emp = _employee_with_balance(temp_db, 1000.0)
    claim = _claim(temp_db, emp["employee_id"], 300.0)
    results, barrier = [], threading.Barrier(8)

    def worker():
        barrier.wait()
        try:
            results.append(update_claim_status(claim["id"], "Approved", ADMIN_ID, db_path=temp_db))
        except ClaimUpdateError as exc:
            results.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8
    assert _balance(temp_db, emp) == 700.0
    assert _status(temp_db, claim) == "Approved"


def test_concurrent_approvals_cannot_overspend(temp_db):
    emp = _employee_with_balance(temp_db, 500.0)
    claims = [_claim(temp_db, emp["employee_id"], 300.0) for _ in range(4)]
    barrier = threading.Barrier(len(claims))
    outcomes = []

    def worker(cid):
        barrier.wait()
        try:
            update_claim_status(cid, "Approved", ADMIN_ID, db_path=temp_db)
            outcomes.append("ok")
        except InsufficientBudgetError:
            outcomes.append("refused")

    threads = [threading.Thread(target=worker, args=(c["id"],)) for c in claims]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 1 and outcomes.count("refused") == 3
    assert _balance(temp_db, emp) == 200.0
    approved = fetch_one(
        "SELECT COUNT(*) AS n FROM expense_claims WHERE employee_id = ? AND status = 'Approved'",
        (emp["employee_id"],), db_path=temp_db,
    )["n"]
    assert approved == 1


def test_missing_claim_returns_false(temp_db):
    assert update_claim_status(99999, "Approved", ADMIN_ID, db_path=temp_db) is False
