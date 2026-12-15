"""
Regression and Integration Tests for Document Type Validation & Security
Verifies:
1. Genuine tax invoice -> Accepted.
2. Restaurant receipt -> Accepted.
3. Aadhaar card -> Rejected.
4. PAN card -> Rejected.
5. Driving licence -> Rejected.
6. College / student ID card -> Rejected.
7. Employee ID card -> Rejected.
8. Random image with no invoice content -> Rejected.
9. Blurred / unreadable invoice -> Re-upload / Manual Review.
10. Genuine invoice containing an employee ID or customer ID -> Not incorrectly rejected.
11. PDF invoice -> Correct validation.
12. Invalid ID upload -> No claim record created in SQLite.
13. Direct submission attempt bypassing the UI -> Blocked by backend validation.
"""

import io
from datetime import date
from pathlib import Path
import pytest
from PIL import Image, ImageDraw

from config import UPLOADS_DIR
from database.db_connection import fetch_one
from database.models import submit_expense_claim, create_claim_record, get_all_claims
from authentication.auth_service import register_employee
from modules.common.document_validator import (
    classify_and_validate_document,
    DocumentCategory,
    sanitize_ocr_text_for_storage,
)
from modules.common.ocr_service import process_invoice_file
from modules.common.verification_rules import (
    verify_document_type,
    RULE_PASSED,
    RULE_REJECTED,
)
from modules.common.decision_agent import DecisionAgent, DECISION_APPROVE, DECISION_REJECT


# =============================================================================
# Synthetic Document Text Fixtures (No Real Personal Data)
# =============================================================================

GENUINE_TAX_INVOICE_TEXT = """
TECHNOCORE SOLUTIONS PVT LTD
Plot 44, Electronic City, Bangalore, Karnataka - 560100
GSTIN: 29AABCT1337Q1Z2
TAX INVOICE
Invoice No: INV-2026-8841
Invoice Date: 12-10-2026
Billed To: Global Media Enterprises

Description                         Qty    Rate       Total
-------------------------------------------------------------
Annual Cloud Hosting Services         1   15,000.00  15,000.00
Database Backup Retention Service     1    2,500.00   2,500.00
-------------------------------------------------------------
Subtotal:                                            17,500.00
CGST @ 9%:                                            1,575.00
SGST @ 9%:                                            1,575.00
Grand Total:                                      INR 20,650.00
-------------------------------------------------------------
Mode of Payment: Corporate Card (Txn #88219)
Authorized Signatory
"""

RESTAURANT_RECEIPT_TEXT = """
THE SPICE ROUTE RESTAURANT & CAFE
MG Road, Bangalore, Karnataka
GSTIN: 29AABCU4411D1ZX
RESTAURANT CASH RECEIPT / BILL
Bill No: RST-2026-9921
Table: 14   Covers: 3
Date: 28-10-2026 20:45

Item                        Qty       Price
-------------------------------------------
1. Paneer Tikka Platter       2      560.00
2. Butter Naan Basket         3      180.00
3. Dal Makhani                1      320.00
4. Mineral Water Bottles      3       90.00
-------------------------------------------
Subtotal:                          1,150.00
CGST (2.5%):                          28.75
SGST (2.5%):                          28.75
Total Amount Payable:           INR 1,207.50
-------------------------------------------
Paid via UPI: Success
Thank you! Visit us again.
"""

AADHAAR_CARD_TEXT = """
GOVERNMENT OF INDIA
Unique Identification Authority of India
Mera Aadhaar, Meri Pehchan
Enrolment No: 2041/10042/08819
To: Rajesh Kumar
Father: Mohan Kumar
Date of Birth / DOB: 14/07/1988
Gender: Male
Helpdesk: 1947 | help@uidai.gov.in
3456 7890 1234
Aadhaar is proof of identity, not of citizenship.
"""

PAN_CARD_TEXT = """
INCOME TAX DEPARTMENT
GOVT. OF INDIA
Permanent Account Number Card
ABCDE1234F
Name: VIKRAM SHARMA
Father's Name: DINESH SHARMA
Date of Birth: 22/04/1992
Signature of Cardholder
"""

DRIVING_LICENCE_TEXT = """
UNION OF INDIA
DRIVING LICENCE
Transport Department - Karnataka State
DL No: KA04-20160009841
Name: ARJUN REDDY
Father's Name: KRISHNA REDDY
Date of Birth: 05/11/1986
Blood Group: B+
Authorization to Drive: LMV, MOTORCYCLE WITH GEAR
Non-Transport Validity: 14/09/2036
Issuing Authority: RTO Bangalore North
"""

COLLEGE_ID_TEXT = """
INDIAN INSTITUTE OF TECHNOLOGY BANGALORE
STUDENT IDENTITY CARD
Academic Year: 2023-2027
Name: Priya Sundaram
Roll No: 23CS042
Enrolment No: IITB-2023-8810
Branch / Course: B.Tech Computer Science
Date of Birth: 19-09-2005
Emergency Contact: +91 98450 11223
Valid Upto: 30-06-2027
Principal / Dean Signature
"""

EMPLOYEE_ID_CARD_TEXT = """
VERTEX SOFTWARE TECHNOLOGIES PRIVATE LIMITED
EMPLOYEE IDENTITY CARD
Name: Manish Verma
Employee Code: EMP-8821
Designation: Senior Lead Consultant
Department: Cloud Infrastructure
Blood Group: O+ Positive
Emergency Contact: +91 98765 43210
Date of Joining: 01-02-2022
Valid Upto: 31-12-2028
Holder Signature
"""

INVOICE_WITH_EMPLOYEE_ID_TEXT = """
METRO LOGISTICS & TRAVELS PVT LTD
GSTIN: 29AABCM8841Z1ZZ
TAX INVOICE / BOOKING RECEIPT
Invoice Number: TRV-2026-0042
Date: 02-11-2026
Client Organization: Acme Corp
Employee ID: EMP-1001
Traveler Name: John Doe
Designation: Senior Architect

Route / Description                 Amount
------------------------------------------
Corporate Airport Transit Taxi    1,850.00
Toll Fees                           200.00
------------------------------------------
Sub-Total:                        2,050.00
CGST 6%:                            123.00
SGST 6%:                            123.00
Total Amount:                  INR 2,296.00
------------------------------------------
Payment Status: Card Settled
"""

RANDOM_NON_INVOICE_TEXT = """
CERTIFICATE OF COMPLETION
This is to certify that Alexander Wright has successfully completed the
12-Week Advanced Deep Learning and Neural Networks Masterclass.
Covered Topics: Transformers, Diffusion Models, PyTorch Optimization.
Issued on: October 20, 2026
Academic Director: Dr. Eleanor Vance
Course ID: DL-884192
"""


# =============================================================================
# Helper function to generate synthetic image files
# =============================================================================

def _create_synthetic_image(text: str, filename: Path) -> Path:
    img = Image.new("RGB", (900, 700), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 40
    for line in text.strip().splitlines():
        if line.strip():
            draw.text((50, y), line.strip(), fill=(0, 0, 0))
            y += 24
        else:
            y += 12
    filename.parent.mkdir(parents=True, exist_ok=True)
    img.save(filename, format="PNG")
    return filename


# =============================================================================
# 1. Genuine Tax Invoice -> Accepted
# =============================================================================

def test_1_genuine_tax_invoice_accepted():
    res = classify_and_validate_document(GENUINE_TAX_INVOICE_TEXT)
    assert res.is_valid is True
    assert res.category == DocumentCategory.GENUINE_INVOICE
    assert "Tax Invoice" in res.document_type_name or "Expense Receipt" in res.document_type_name
    assert len(res.detected_invoice_signals) >= 2


# =============================================================================
# 2. Restaurant Receipt -> Accepted
# =============================================================================

def test_2_restaurant_receipt_accepted():
    res = classify_and_validate_document(RESTAURANT_RECEIPT_TEXT)
    assert res.is_valid is True
    assert res.category == DocumentCategory.GENUINE_INVOICE
    assert len(res.detected_invoice_signals) >= 2


# =============================================================================
# 3. Aadhaar Card -> Rejected
# =============================================================================

def test_3_aadhaar_card_rejected():
    res = classify_and_validate_document(AADHAAR_CARD_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert res.document_type_name == "Aadhaar Card"
    assert "Invalid document" in res.user_message


# =============================================================================
# 4. PAN Card -> Rejected
# =============================================================================

def test_4_pan_card_rejected():
    res = classify_and_validate_document(PAN_CARD_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert res.document_type_name == "PAN Card"
    assert "Invalid document" in res.user_message


# =============================================================================
# 5. Driving Licence -> Rejected
# =============================================================================

def test_5_driving_licence_rejected():
    res = classify_and_validate_document(DRIVING_LICENCE_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert res.document_type_name == "Driving Licence"
    assert "Invalid document" in res.user_message


# =============================================================================
# 6. College / Student ID Card -> Rejected
# =============================================================================

def test_6_college_id_card_rejected():
    res = classify_and_validate_document(COLLEGE_ID_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert res.document_type_name == "Student ID Card"
    assert "Invalid document" in res.user_message


# =============================================================================
# 7. Employee ID Card -> Rejected
# =============================================================================

def test_7_employee_id_card_rejected():
    res = classify_and_validate_document(EMPLOYEE_ID_CARD_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert res.document_type_name == "Employee ID Card"
    assert "Invalid document" in res.user_message


# =============================================================================
# 8. Random Image with No Invoice Content -> Rejected
# =============================================================================

def test_8_random_non_invoice_document_rejected():
    res = classify_and_validate_document(RANDOM_NON_INVOICE_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.NON_INVOICE
    assert "Invalid document" in res.user_message


# =============================================================================
# 9. Blurred / Unreadable Invoice -> Re-upload or Manual Review
# =============================================================================

def test_9_blurred_unreadable_document():
    # Insufficient characters
    res_blurred = classify_and_validate_document("xyz 123", ocr_status="FAILED")
    assert res_blurred.is_valid is False
    assert res_blurred.category == DocumentCategory.UNCLEAR_DOCUMENT
    assert "Unclear document image" in res_blurred.user_message


# =============================================================================
# 10. Genuine Invoice Containing Employee ID -> NOT Incorrectly Rejected
# =============================================================================

def test_10_genuine_invoice_with_employee_id_accepted():
    res = classify_and_validate_document(INVOICE_WITH_EMPLOYEE_ID_TEXT)
    assert res.is_valid is True
    assert res.category == DocumentCategory.GENUINE_INVOICE
    assert res.category != DocumentCategory.IDENTITY_DOCUMENT


# =============================================================================
# 11. PDF Invoice -> Correct Validation
# =============================================================================

def test_11_pdf_invoice_validation():
    # PDF invoices containing digital or OCR-extracted text
    res = classify_and_validate_document(GENUINE_TAX_INVOICE_TEXT, mime_type="application/pdf")
    assert res.is_valid is True
    assert res.category == DocumentCategory.GENUINE_INVOICE


# =============================================================================
# 12. Invalid ID Upload -> No Claim Record Created in SQLite
# =============================================================================

def test_12_invalid_id_upload_creates_no_sqlite_record(temp_db, tmp_path):
    # Setup employee
    _, _, emp_data = register_employee(
        username="id.test.user",
        email="idtest@company.com",
        password="Password!123",
        full_name="ID Test User",
        department="Engineering",
        designation="Software Engineer",
        monthly_budget=5000.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    user_id = emp_data["user_id"]
    emp_id = emp_data["employee_id"]

    # Generate synthetic Aadhaar image file
    fake_aadhaar_file = tmp_path / "aadhaar_sample.png"
    _create_synthetic_image(AADHAAR_CARD_TEXT, fake_aadhaar_file)

    initial_claims = get_all_claims(db_path=temp_db)
    initial_count = len(initial_claims)

    # Attempt submission with Aadhaar OCR raw text
    with pytest.raises(ValueError, match="Invalid document"):
        submit_expense_claim(
            actor_user_id=user_id,
            requested_employee_id=emp_id,
            category="Meals & Client Entertainment",
            amount=500.0,
            expense_date=date.today(),
            merchant_name="Aadhaar Document",
            description="Attempted submission",
            invoice_path="aadhaar_sample.png",
            invoice_filename="aadhaar_sample.png",
            invoice_file_size=1024,
            invoice_mime_type="image/png",
            ocr_raw_text=AADHAAR_CARD_TEXT,
            db_path=temp_db,
        )

    # Verify no claim record was created in SQLite
    after_claims = get_all_claims(db_path=temp_db)
    assert len(after_claims) == initial_count

    # Verify budget and balance were NOT altered
    emp_row = fetch_one("SELECT current_balance, monthly_budget FROM employees WHERE id = ?", (emp_id,), db_path=temp_db)
    assert float(emp_row["current_balance"]) == 5000.0
    assert float(emp_row["monthly_budget"]) == 5000.0


# =============================================================================
# 13. Direct Submission Attempt Bypassing UI -> Blocked by Backend Validation
# =============================================================================

def test_13_direct_submission_bypassing_ui_blocked(temp_db):
    _, _, emp_data = register_employee(
        username="bypass.user",
        email="bypass@company.com",
        password="Password!123",
        full_name="Bypass User",
        department="Marketing",
        designation="Marketing Specialist",
        monthly_budget=4000.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    user_id = emp_data["user_id"]
    emp_id = emp_data["employee_id"]

    # Direct call with PAN card OCR text
    with pytest.raises(ValueError, match="Invalid document"):
        submit_expense_claim(
            actor_user_id=user_id,
            requested_employee_id=emp_id,
            category="Travel & Commute",
            amount=1200.0,
            expense_date=date.today(),
            merchant_name="PAN Card Direct Post",
            description="Bypassing UI",
            invoice_path="pan_card.png",
            invoice_filename="pan_card.png",
            invoice_file_size=2048,
            invoice_mime_type="image/png",
            ocr_raw_text=PAN_CARD_TEXT,
            db_path=temp_db,
        )

    # Direct call with college ID card text
    with pytest.raises(ValueError, match="Invalid document"):
        submit_expense_claim(
            actor_user_id=user_id,
            requested_employee_id=emp_id,
            category="Office Supplies & Hardware",
            amount=800.0,
            expense_date=date.today(),
            merchant_name="College ID Direct Post",
            description="Bypassing UI",
            invoice_path="college_id.png",
            invoice_filename="college_id.png",
            invoice_file_size=2048,
            invoice_mime_type="image/png",
            ocr_raw_text=COLLEGE_ID_TEXT,
            db_path=temp_db,
        )

    # Verify no claims were inserted
    claims = fetch_one("SELECT COUNT(*) as count FROM expense_claims WHERE employee_id = ?", (emp_id,), db_path=temp_db)
    assert claims["count"] == 0



# =============================================================================
# 14. Hostel ID Card -> Rejected
# =============================================================================

HOSTEL_ID_TEXT = """
XYZ MEMORIAL BOYS HOSTEL
HOSTEL IDENTITY CARD
Name: Rajesh S
Room No: B-204
Block: Emerald Block
Roll No: 22BCS041
College: ABC Institute of Technology
Valid Till: May 2026
Warden Signature
"""

def test_14_hostel_id_card_rejected():
    res = classify_and_validate_document(HOSTEL_ID_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.IDENTITY_DOCUMENT
    assert "Hostel" in res.document_type_name or "Identity" in res.document_type_name
    assert "Invalid document" in res.user_message


# =============================================================================
# 15. Admin Review Consistency: ID Card Never Receives 'Approve' Recommendation
# =============================================================================

def test_15_admin_review_consistency_id_card_never_approved():
    from modules.common.audit_results import _run_checks
    fake_claim = {
        "id": 9999,
        "claim_reference": "CLM-202611-9999",
        "employee_id": 1,
        "category": "Travel & Commute",
        "amount": 500.0,
        "currency": "INR",
        "expense_date": str(date.today()),
        "merchant_name": "Hostel Resident",
        "description": "[ID-001] Hostel card",
        "invoice_path": "hostel_card.png",
        "invoice_filename": "hostel_card.png",
        "invoice_file_size": 1024,
        "invoice_mime_type": "image/png",
        "status": "Pending",
        "monthly_budget": 5000.0,
        "current_balance": 5000.0,
        "ocr_raw_text": HOSTEL_ID_TEXT,
        "ocr_status": "INVALID_DOCUMENT",
        "ocr_confidence": 75.0,
    }
    audit_res = _run_checks(fake_claim)
    rec_label, rec_tone, rec_icon, rec_desc = audit_res["recommendation"]

    # MUST NEVER BE APPROVE
    assert rec_label == "Reject"
    assert rec_tone == "red"
    # MUST contain the detected issue
    assert len(audit_res["issues"]) > 0
    assert any("Invalid document" in issue for issue in audit_res["issues"])
    # Invoice card must indicate invalid document
    inv_card = audit_res["cards"][0]
    assert inv_card[1] is False  # Passed is False
    assert inv_card[3] == "Invalid Document"


# =============================================================================
# 16. Invoice with Missing Amount -> Manual Review Required
# =============================================================================

def test_16_invoice_missing_amount_triggers_manual_review():
    from modules.common.verification_rules import verify_invoice_completeness, RULE_MANUAL_REVIEW
    res = verify_invoice_completeness({
        "invoice_number": "INV-2026-001",
        "invoice_date": str(date.today()),
        "vendor_name": "Valid Vendor Ltd",
        "amount": 0.0,  # Missing or zero amount
        "currency": "INR",
    })
    assert res.status == RULE_MANUAL_REVIEW
    assert "positive claim amount" in res.reason


# =============================================================================
# 17. Low-Quality OCR Extraction -> Triggers Manual Review
# =============================================================================

def test_17_low_quality_ocr_triggers_manual_review():
    agent = DecisionAgent(manual_review_threshold=25000.0, min_ocr_confidence=60.0)
    from modules.common.verification_rules import RuleResult, RULE_PASSED
    res = agent.evaluate(
        invoice_check=RuleResult("Invoice", RULE_PASSED, True, "Valid invoice"),
        duplicate_check=RuleResult("Duplicate", RULE_PASSED, True, "No duplicate"),
        expiry_check=RuleResult("Expiry", RULE_PASSED, True, "Valid date"),
        budget_check=RuleResult("Budget", RULE_PASSED, True, "Within budget"),
        ocr_quality={"status": "SUCCESS", "confidence": 35.0},  # Low confidence < 60%
    )
    assert res.recommendation == "Manual Review"
    assert any("below minimum quality threshold" in r for r in res.reasons)


# =============================================================================
# 18. Browser Screenshot / Webpage Rejected
# =============================================================================

BROWSER_SCREENSHOT_TEXT = """
https://app.github.com/pulls?q=is%3Aopen+is%3Apr
New Tab | Chrome
File Edit View History Bookmarks Window Help
-------------------------------------------------------------------------------
GitHub, Inc. [US] | https://github.com/myorg/expense_audit_system
-------------------------------------------------------------------------------
Pull requests · Issues · Marketplace · Explore
Search or jump to...                                      Sign in  Sign up
Total 4 open pull requests
1. Fix invoice upload validation #42
2. Add automated test cases #43
All rights reserved. Terms of service. Privacy policy.
"""

def test_18_browser_screenshot_rejected():
    res = classify_and_validate_document(BROWSER_SCREENSHOT_TEXT)
    assert res.is_valid is False
    assert res.category == DocumentCategory.NON_INVOICE
    assert "Browser Screenshot" in res.document_type_name or "Non-Invoice" in res.document_type_name
    assert "Invalid document" in res.user_message


# =============================================================================
# 19. Missing OCR Fields Remain Empty (No Fabricated Defaults)
# =============================================================================

def test_19_missing_ocr_fields_remain_empty_no_defaults():
    from modules.common.ocr_service import extract_category, extract_invoice_date, extract_vendor_name
    unrelated_text = "This is a general paragraph describing an algorithm without any merchant or dates."
    
    cat = extract_category(unrelated_text, vendor="")
    assert cat is None  # Must NOT default silently to 'Travel & Commute'

    dt = extract_invoice_date(unrelated_text)
    assert dt is None  # Must NOT default silently to today's date

    vnd = extract_vendor_name(unrelated_text)
    assert vnd is None  # Must NOT default to random strings or top line


# =============================================================================
# 20. Admin Sees Persisted Traceability Data Without Re-running OCR
# =============================================================================

def test_20_admin_sees_persisted_traceability_data(tmp_path):
    from database.db_connection import init_db
    from database.models import create_claim_record, get_claim_by_id
    import json

    db_file = tmp_path / "test_admin_ocr.db"
    init_db(db_file)

    traceability_data = {
        "ocr_extracted": {
            "invoice_number": "INV-2026-9001",
            "invoice_date": "2026-10-15",
            "vendor_name": "Verified Cloud Corp",
            "category": "Software & SaaS Subscriptions",
            "amount": 4500.0,
        },
        "submitted_values": {
            "invoice_number": "INV-2026-9001",
            "invoice_date": "2026-10-15",
            "vendor_name": "Verified Cloud Corp",
            "category": "Software & SaaS Subscriptions",
            "amount": 4500.0,
        },
        "field_sources": {
            "invoice_number": "OCR_EXTRACTED",
            "invoice_date": "OCR_EXTRACTED",
            "vendor_name": "OCR_EXTRACTED",
            "category": "OCR_EXTRACTED",
            "amount": "OCR_EXTRACTED",
        },
        "document_validation": {
            "category": "GENUINE_INVOICE",
            "document_type_name": "Tax Invoice",
        }
    }

    claim = create_claim_record(
        employee_id=1,
        category="Software & SaaS Subscriptions",
        amount=4500.0,
        expense_date=date(2026, 10, 15),
        merchant_name="Verified Cloud Corp",
        description="[INV-2026-9001] Cloud services",
        invoice_path="verified_cloud.png",
        invoice_filename="verified_cloud.png",
        invoice_file_size=2048,
        invoice_mime_type="image/png",
        invoice_number="INV-2026-9001",
        ocr_status="SUCCESS",
        ocr_confidence=88.5,
        ocr_raw_text="Tax Invoice\nInvoice No: INV-2026-9001\nTotal: 4500.00",
        document_validation_status="GENUINE_INVOICE",
        extracted_fields_json=json.dumps(traceability_data),
        db_path=db_file,
    )

    loaded = get_claim_by_id(claim["id"], db_path=db_file)
    assert loaded["ocr_status"] == "SUCCESS"
    assert loaded["ocr_confidence"] == 88.5
    assert loaded["document_validation_status"] == "GENUINE_INVOICE"
    
    parsed = json.loads(loaded["extracted_fields_json"])
    assert parsed["ocr_extracted"]["invoice_number"] == "INV-2026-9001"
    assert parsed["field_sources"]["invoice_number"] == "OCR_EXTRACTED"


# =============================================================================
# 21. Approved vs Rejected Budget Calculation Consistency
# =============================================================================

def test_21_approved_vs_rejected_budget_consistency(tmp_path):
    from database.db_connection import init_db, fetch_one
    from database.models import create_claim_record, update_claim_status

    db_file = tmp_path / "test_budget.db"
    init_db(db_file)

    # Check employee initial balance
    emp = fetch_one("SELECT current_balance, monthly_budget FROM employees WHERE id = 1", db_path=db_file)
    initial_balance = float(emp["current_balance"])

    # 1. Create a claim
    claim = create_claim_record(
        employee_id=1,
        category="Software & SaaS Subscriptions",
        amount=1000.0,
        expense_date=date.today(),
        merchant_name="Vendor",
        description="Pending claim",
        invoice_path="inv.png",
        invoice_filename="inv.png",
        invoice_file_size=1024,
        invoice_mime_type="image/png",
        db_path=db_file,
    )

    # Pending status does NOT deduct balance
    emp_pending = fetch_one("SELECT current_balance FROM employees WHERE id = 1", db_path=db_file)
    assert float(emp_pending["current_balance"]) == initial_balance

    # 2. Reject the claim -> Balance remains unchanged
    update_claim_status(claim["id"], "Rejected", admin_user_id=1, admin_remarks="Policy violation", db_path=db_file)
    emp_rejected = fetch_one("SELECT current_balance FROM employees WHERE id = 1", db_path=db_file)
    assert float(emp_rejected["current_balance"]) == initial_balance

    # 3. Create another claim and approve -> Balance is deducted
    claim2 = create_claim_record(
        employee_id=1,
        category="Software & SaaS Subscriptions",
        amount=1500.0,
        expense_date=date.today(),
        merchant_name="Vendor",
        description="Approved claim",
        invoice_path="inv2.png",
        invoice_filename="inv2.png",
        invoice_file_size=1024,
        invoice_mime_type="image/png",
        db_path=db_file,
    )
    update_claim_status(claim2["id"], "Approved", admin_user_id=1, db_path=db_file)
    emp_approved = fetch_one("SELECT current_balance FROM employees WHERE id = 1", db_path=db_file)
    assert float(emp_approved["current_balance"]) == initial_balance - 1500.0
