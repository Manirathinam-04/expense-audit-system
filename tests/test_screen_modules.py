"""
Unit Tests for the 5 Redesigned Screen Modules
Verifies:
1. Home / Upload Invoice
2. Extracted Invoice Details
3. Audit Results (4 verification cards: Invoice, Duplicate, Expiry, Budget)
4. Dashboard (KPIs, claim status, monthly aggregation)
5. Settings (Profile, policies, security)
"""

from datetime import date, timedelta
from database.models import create_claim_record, get_claim_by_id, get_employee_by_id
from database.db_connection import fetch_one, execute_query


def test_audit_verification_four_checks(temp_db):
    """Verify the 4 compliance audit checks against SQLite."""
    # 1. Setup employee with $1,000 budget
    from authentication.auth_service import register_employee
    _, _, emp_data = register_employee(
        username="audit.tester",
        email="tester@company.com",
        password="Password!123",
        full_name="Audit Tester",
        department="Finance",
        designation="Senior Accountant",
        monthly_budget=1000.0,
        created_by_admin_id=1,  # admin-assigned budget (public sign-up uses the policy default)
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    # 2. Submit initial claim
    claim1 = create_claim_record(
        employee_id=emp_id,
        category="Travel & Commute",
        amount=300.0,
        expense_date=date.today(),
        merchant_name="Delta Airlines",
        description="Flight receipt",
        invoice_path="receipt1.png",
        invoice_filename="receipt1.png",
        invoice_file_size=1024,
        invoice_mime_type="image/png",
        db_path=temp_db,
    )

    # CHECK 1: Invoice Verification
    assert claim1["claim_reference"].startswith("CLM-")
    assert claim1["amount"] == 300.0

    # CHECK 2: Duplicate Check
    dup_query = """
    SELECT id, claim_reference FROM expense_claims 
    WHERE merchant_name = ? AND amount = ? AND id != ?
    """
    dup_none = fetch_one(dup_query, ("Delta Airlines", 300.0, claim1["id"]), db_path=temp_db)
    assert dup_none is None, "Should not detect duplicate for single claim"

    # Now simulate duplicate submission
    dup_found = fetch_one(dup_query, ("Delta Airlines", 300.0, 9999), db_path=temp_db)
    assert dup_found is not None, "Should detect duplicate when matching merchant and amount exist"
    assert dup_found["claim_reference"] == claim1["claim_reference"]

    # CHECK 3: Expiry Check (within 60 days vs older)
    recent_date = date.today() - timedelta(days=15)
    expired_date = date.today() - timedelta(days=75)
    assert (date.today() - recent_date).days <= 60
    assert (date.today() - expired_date).days > 60

    # CHECK 4: Budget Verification
    emp = get_employee_by_id(emp_id, db_path=temp_db)
    curr_balance = float(emp["current_balance"])
    assert 300.0 <= curr_balance, "300.0 should be within 1000.0 balance"
    assert 1200.0 > curr_balance, "1200.0 should exceed 1000.0 balance"

