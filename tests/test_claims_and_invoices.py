"""
Test Invoice Upload Validation, Secure Storage, and Expense Claim Workflow
"""

import io
from datetime import date
from PIL import Image
from modules.invoice_upload import validate_invoice_file, save_invoice_file
from authentication.auth_service import register_employee
from database.models import (
    create_claim_record,
    get_claim_by_id,
    update_claim_status,
    get_employee_by_id,
    get_system_stats,
)


class MockUploadedFile:
    """Mock Streamlit UploadedFile object."""
    def __init__(self, name: str, data: bytes):
        self.name = name
        self.size = len(data)
        self._buffer = io.BytesIO(data)

    def read(self, *args):
        return self._buffer.read(*args)

    def seek(self, *args):
        return self._buffer.seek(*args)

    def tell(self):
        return self._buffer.tell()


def create_dummy_png_bytes() -> bytes:
    """Generate minimal valid PNG binary bytes."""
    img = Image.new("RGB", (100, 100), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_invoice_validation_valid_png():
    """Verify genuine PNG invoice passes validation."""
    data = create_dummy_png_bytes()
    mock_file = MockUploadedFile("receipt.png", data)
    valid, err, meta = validate_invoice_file(mock_file)
    assert valid is True
    assert meta["extension"] == "png"
    assert meta["mime_type"] == "image/png"


def test_invoice_validation_valid_pdf():
    """Verify genuine PDF document passes validation."""
    pdf_data = b"%PDF-1.4\n%mock invoice contents\n%%EOF"
    mock_file = MockUploadedFile("flight_ticket.pdf", pdf_data)
    valid, err, meta = validate_invoice_file(mock_file)
    assert valid is True
    assert meta["extension"] == "pdf"
    assert meta["mime_type"] == "application/pdf"


def test_invoice_validation_rejected_extensions():
    """Verify executable or dangerous extensions are rejected."""
    mock_file = MockUploadedFile("malicious_script.exe", b"binary content")
    valid, err, meta = validate_invoice_file(mock_file)
    assert valid is False
    assert "Unsupported file format" in err


def test_invoice_validation_size_limit():
    """Verify files larger than 10MB are rejected."""
    # 11MB file
    large_data = b"0" * (11 * 1024 * 1024)
    mock_file = MockUploadedFile("huge_file.jpg", large_data)
    valid, err, meta = validate_invoice_file(mock_file)
    assert valid is False
    assert "exceeds maximum allowed size" in err


def test_claim_submission_and_lifecycle(temp_db):
    """Verify end-to-end claim submission, sequence reference, approval, and balance deduction."""
    # Register employee with $2,000 budget
    _, _, emp_data = register_employee(
        username="rebecca.chambers",
        email="rebecca@company.com",
        password="Password!123",
        full_name="Rebecca Chambers",
        department="Human Resources",
        designation="HR Specialist",
        monthly_budget=2000.0,
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    # Submit claim for $250.00
    claim_res = create_claim_record(
        employee_id=emp_id,
        category="Office Supplies & Hardware",
        amount=250.0,
        expense_date=date(2026, 11, 2),
        merchant_name="Staples Enterprise",
        description="Ergonomic keyboard and monitor stand",
        invoice_path="receipt_clm_001.png",
        invoice_filename="staples_receipt.png",
        invoice_file_size=20480,
        invoice_mime_type="image/png",
        currency="USD",
        db_path=temp_db,
    )

    assert claim_res["claim_reference"].startswith("CLM-")
    claim_id = claim_res["id"]

    # Verify claim record in database
    claim = get_claim_by_id(claim_id, db_path=temp_db)
    assert claim["status"] == "Pending"
    assert float(claim["amount"]) == 250.0
    assert claim["merchant_name"] == "Staples Enterprise"

    # Admin approves the claim
    admin_id = 1
    update_claim_status(
        claim_id=claim_id,
        new_status="Approved",
        admin_user_id=admin_id,
        admin_remarks="Approved per standard office hardware policy.",
        db_path=temp_db,
    )

    # Claim should be Approved
    updated_claim = get_claim_by_id(claim_id, db_path=temp_db)
    assert updated_claim["status"] == "Approved"
    assert updated_claim["admin_remarks"] == "Approved per standard office hardware policy."

    # Employee balance should be deducted from $2000 to $1750
    emp_after = get_employee_by_id(emp_id, db_path=temp_db)
    assert float(emp_after["current_balance"]) == 1750.0


def test_claim_rejection_workflow(temp_db):
    """Verify rejecting a claim records rejection remarks without balance deduction."""
    _, _, emp_data = register_employee(
        username="barry.burton",
        email="barry@company.com",
        password="BarryPassword!123",
        full_name="Barry Burton",
        department="Engineering",
        designation="Security Architect",
        monthly_budget=1500.0,
        created_by_admin_id=1,  # admin-assigned budget (public sign-up uses the policy default)
        db_path=temp_db,
    )
    emp_id = emp_data["employee_id"]

    claim_res = create_claim_record(
        employee_id=emp_id,
        category="Meals & Client Entertainment",
        amount=500.0,
        expense_date=date(2026, 11, 1),
        merchant_name="Luxury Steakhouse",
        description="Dinner with acquaintance",
        invoice_path="receipt_barry_001.jpg",
        invoice_filename="steakhouse.jpg",
        invoice_file_size=15420,
        invoice_mime_type="image/jpeg",
        currency="USD",
        db_path=temp_db,
    )

    claim_id = claim_res["id"]

    # Admin rejects claim
    update_claim_status(
        claim_id=claim_id,
        new_status="Rejected",
        admin_user_id=1,
        admin_remarks="Non-business related entertainment is ineligible for reimbursement.",
        db_path=temp_db,
    )

    claim_after = get_claim_by_id(claim_id, db_path=temp_db)
    assert claim_after["status"] == "Rejected"
    assert "ineligible" in claim_after["admin_remarks"]

    # Balance remains untouched at $1500
    emp_after = get_employee_by_id(emp_id, db_path=temp_db)
    assert float(emp_after["current_balance"]) == 1500.0
