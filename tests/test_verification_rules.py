"""
Unit Tests for Basic Verification Rules
Verifies:
1. Invoice completeness check (mandatory fields, missing fields -> MANUAL_REVIEW).
2. Duplicate detection (normalized invoice number match -> REJECT; identical merchant, amount, date -> REJECT; reprocessing safety).
3. Expiry verification (90-day inclusive validity window; <=90 -> PASS; >90 -> REJECT; future date -> MANUAL_REVIEW).
4. Budget verification (amount <= remaining balance -> PASS; amount == remaining balance -> PASS; amount > remaining balance -> REJECT; negative balance prevention; excluded pending/rejected claims).
5. High-value amount threshold (> ₹25,000 policy threshold -> MANUAL_REVIEW).
"""

from datetime import date, timedelta
from pathlib import Path
import pytest

from config import CLAIM_VALIDITY_DAYS, MANUAL_REVIEW_THRESHOLD
from modules.common.verification_rules import (
    verify_invoice_completeness,
    verify_duplicate_claim,
    verify_expiry,
    verify_budget,
    verify_amount_threshold,
    RULE_PASSED,
    RULE_MANUAL_REVIEW,
    RULE_REJECTED,
)
from database.db_connection import execute_commit, fetch_one, init_db
from database.models import create_claim_record
from authentication.auth_service import register_employee


# -----------------------------------------------------------------------------
# 1. Invoice Completeness Check
# -----------------------------------------------------------------------------

def test_invoice_completeness_passes_when_all_valid():
    inv_data = {
        "invoice_number": "INV-2026-101",
        "invoice_date": date.today(),
        "vendor_name": "Microsoft Cloud",
        "amount": 12500.0,
        "currency": "INR",
    }
    res = verify_invoice_completeness(inv_data)
    assert res.status == RULE_PASSED
    assert res.passed is True


def test_invoice_completeness_flags_missing_fields():
    # Missing invoice number
    res1 = verify_invoice_completeness({
        "invoice_number": "",
        "invoice_date": date.today(),
        "vendor_name": "Amazon",
        "amount": 500.0,
        "currency": "INR",
    })
    assert res1.status == RULE_MANUAL_REVIEW
    assert "invoice number" in res1.reason

    # Missing amount / zero amount
    res2 = verify_invoice_completeness({
        "invoice_number": "INV-001",
        "invoice_date": date.today(),
        "vendor_name": "Amazon",
        "amount": 0.0,
        "currency": "INR",
    })
    assert res2.status == RULE_MANUAL_REVIEW
    assert "positive claim amount" in res2.reason

    # Missing vendor
    res3 = verify_invoice_completeness({
        "invoice_number": "INV-001",
        "invoice_date": date.today(),
        "vendor_name": "",
        "amount": 100.0,
        "currency": "INR",
    })
    assert res3.status == RULE_MANUAL_REVIEW
    assert "vendor name" in res3.reason


# -----------------------------------------------------------------------------
# 2. Duplicate Detection
# -----------------------------------------------------------------------------

def test_duplicate_detection_normalized_invoice_number(temp_db):
    # Setup employee first
    _, _, emp_data = register_employee(
        username="dup.tester",
        email="dup@company.com",
        password="Password!123",
        full_name="Duplicate Tester",
        department="Engineering",
        designation="Software Engineer",
        monthly_budget=5000.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    # Insert existing claim with invoice number "INV-2026-8800"
    create_claim_record(
        employee_id=emp_id,
        category="Software",
        amount=1500.0,
        expense_date=date.today(),
        merchant_name="JetBrains",
        description="[INV-2026-8800] License",
        invoice_path="inv1.png",
        invoice_filename="inv1.png",
        invoice_file_size=1000,
        invoice_mime_type="image/png",
        invoice_number="INV-2026-8800",
        db_path=temp_db,
    )

    # Check case-insensitive and whitespace-insensitive duplicate
    res = verify_duplicate_claim(
        invoice_number="  inv-2026-8800  ",
        merchant_name="JetBrains",
        amount=1500.0,
        expense_date=date.today(),
        current_claim_id=None,
        db_path=temp_db,
    )
    assert res.status == RULE_REJECTED
    assert res.passed is False
    assert "Duplicate invoice number" in res.reason


def test_duplicate_detection_allows_same_claim_reprocessing(temp_db):
    _, _, emp_data = register_employee(
        username="reprocess.tester",
        email="reprocess@company.com",
        password="Password!123",
        full_name="Reprocess Tester",
        department="Engineering",
        designation="Software Engineer",
        monthly_budget=5000.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    claim = create_claim_record(
        employee_id=emp_id,
        category="Software",
        amount=1500.0,
        expense_date=date.today(),
        merchant_name="JetBrains",
        description="[INV-2026-8800] License",
        invoice_path="inv1.png",
        invoice_filename="inv1.png",
        invoice_file_size=1000,
        invoice_mime_type="image/png",
        invoice_number="INV-2026-8800",
        db_path=temp_db,
    )

    # Passing current_claim_id must NOT flag itself as a duplicate
    res = verify_duplicate_claim(
        invoice_number="INV-2026-8800",
        merchant_name="JetBrains",
        amount=1500.0,
        expense_date=date.today(),
        current_claim_id=claim["id"],
        db_path=temp_db,
    )
    assert res.status == RULE_PASSED
    assert res.passed is True


# -----------------------------------------------------------------------------
# 3. Expiry Verification (90-day inclusive policy window)
# -----------------------------------------------------------------------------

def test_expiry_boundary_conditions():
    today = date.today()

    # Case A: Invoice today (0 days old) -> PASS
    res0 = verify_expiry(today)
    assert res0.status == RULE_PASSED

    # Case B: Invoice 45 days old -> PASS
    res45 = verify_expiry(today - timedelta(days=45))
    assert res45.status == RULE_PASSED

    # Case C: Exactly 90 days old (inclusive boundary) -> PASS
    res90 = verify_expiry(today - timedelta(days=90))
    assert res90.status == RULE_PASSED

    # Case D: 91 days old -> REJECT
    res91 = verify_expiry(today - timedelta(days=91))
    assert res91.status == RULE_REJECTED
    assert "91 days old" in res91.reason
    assert "90-day" in res91.reason

    # Case E: 120 days old (TC6 from academic review) -> REJECT
    res120 = verify_expiry(today - timedelta(days=120))
    assert res120.status == RULE_REJECTED
    assert "120 days old" in res120.reason

    # Case F: Future date -> MANUAL REVIEW
    res_future = verify_expiry(today + timedelta(days=5))
    assert res_future.status == RULE_MANUAL_REVIEW
    assert "Future invoice date" in res_future.reason

    # Case G: Invalid date string -> MANUAL REVIEW
    res_inv = verify_expiry("not-a-valid-date")
    assert res_inv.status == RULE_MANUAL_REVIEW


# -----------------------------------------------------------------------------
# 4. Budget Verification
# -----------------------------------------------------------------------------

def test_budget_within_and_equal_balance(temp_db):
    _, _, emp_data = register_employee(
        username="budget.tester",
        email="budget@company.com",
        password="Password!123",
        full_name="Budget Tester",
        department="Finance",
        designation="Financial Analyst",
        monthly_budget=3500.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    # Claim amount less than balance (500 <= 3500)
    res1 = verify_budget(
        employee_id=emp_id,
        claim_amount=500.0,
        current_balance=3500.0,
        monthly_budget=3500.0,
        db_path=temp_db,
    )
    assert res1.status == RULE_PASSED

    # Claim amount exactly equal to balance (3500 == 3500) -> PASS
    res2 = verify_budget(
        employee_id=emp_id,
        claim_amount=3500.0,
        current_balance=3500.0,
        monthly_budget=3500.0,
        db_path=temp_db,
    )
    assert res2.status == RULE_PASSED


def test_budget_overspend_rejects(temp_db):
    _, _, emp_data = register_employee(
        username="over.tester",
        email="over@company.com",
        password="Password!123",
        full_name="Overspend Tester",
        department="Finance",
        designation="Financial Analyst",
        monthly_budget=3500.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    # TC7: Over-budget by 500 (balance 3500, claim 4000)
    res_over = verify_budget(
        employee_id=emp_id,
        claim_amount=4000.0,
        current_balance=3500.0,
        monthly_budget=3500.0,
        db_path=temp_db,
    )
    assert res_over.status == RULE_REJECTED
    assert "exceeds available budget balance" in res_over.reason


# -----------------------------------------------------------------------------
# 5. Amount Threshold Verification
# -----------------------------------------------------------------------------

def test_amount_threshold_manual_review():
    # <= 25,000 -> PASS
    res_ok = verify_amount_threshold(25000.0)
    assert res_ok.status == RULE_PASSED

    # > 25,000 -> MANUAL REVIEW (TC5)
    res_high = verify_amount_threshold(25000.01)
    assert res_high.status == RULE_MANUAL_REVIEW
    assert "manual review threshold" in res_high.reason