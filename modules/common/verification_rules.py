"""
Verification Rules Module
Clean, reusable, and independently testable compliance checks for expense claims:
1. Invoice Completeness Check
2. Duplicate Detection
3. Expiry Verification (90-day validity window)
4. Budget Verification (remaining balance & overspend)
5. High-Value Threshold Verification (₹25,000 policy threshold)
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Any, Optional, List

from config import (
    CURRENCY_SYMBOL,
    CURRENCY_CODE,
    CLAIM_VALIDITY_DAYS,
    MANUAL_REVIEW_THRESHOLD,
)
from database.db_connection import fetch_one, execute_query


# Standardized Rule Status Constants
RULE_PASSED = "PASSED"
RULE_MANUAL_REVIEW = "MANUAL_REVIEW"
RULE_REJECTED = "REJECTED"


@dataclass
class RuleResult:
    """Standardized result returned by each verification rule."""
    name: str
    status: str  # PASSED, MANUAL_REVIEW, REJECTED
    passed: bool
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "passed": self.passed,
            "reason": self.reason,
            "details": self.details,
        }


def to_date_object(value: Any) -> Optional[date]:
    """Convert string or datetime to date object."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        pass
    try:
        return datetime.strptime(str(value)[:10], "%d-%m-%Y").date()
    except ValueError:
        return None


def verify_invoice_completeness(invoice_data: Dict[str, Any]) -> RuleResult:
    """
    Check 1: Mandatory Field Completeness.
    Mandatory fields: invoice_number, invoice_date, vendor_name, amount > 0, currency.
    Missing mandatory information -> MANUAL_REVIEW.
    """
    inv_num = str(invoice_data.get("invoice_number") or "").strip()
    if not inv_num:
        # Fallback check on description or claim_reference for legacy/seeded records
        desc = str(invoice_data.get("description") or "").strip()
        if desc.startswith("[") and "]" in desc:
            inv_num = desc[1:desc.index("]")].strip()
        elif invoice_data.get("claim_reference"):
            inv_num = str(invoice_data.get("claim_reference")).strip()

    inv_date = to_date_object(invoice_data.get("invoice_date") or invoice_data.get("expense_date"))
    vendor = str(invoice_data.get("vendor_name") or invoice_data.get("merchant_name") or "").strip()
    currency = str(invoice_data.get("currency") or CURRENCY_CODE).strip()

    try:
        amount = float(invoice_data.get("amount") or 0.0)
    except (ValueError, TypeError):
        amount = 0.0

    missing = []
    if not inv_num:  # "3" is a valid number on small-business invoices
        missing.append("invoice number")
    if not inv_date:
        missing.append("valid invoice date")
    if len(vendor) < 2:
        missing.append("vendor name")
    if amount <= 0:
        missing.append("positive claim amount")
    if not currency:
        missing.append("currency")

    if missing:
        return RuleResult(
            name="Invoice Completeness",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason=f"Missing or incomplete mandatory field(s): {', '.join(missing)}.",
            details={"missing_fields": missing, "provided_fields": invoice_data},
        )

    return RuleResult(
        name="Invoice Completeness",
        status=RULE_PASSED,
        passed=True,
        reason="Invoice contains all mandatory fields with valid values.",
        details={"invoice_number": inv_num, "invoice_date": str(inv_date), "vendor": vendor, "amount": amount},
    )


def verify_duplicate_claim(
    invoice_number: str,
    merchant_name: str,
    amount: float,
    expense_date: Any,
    current_claim_id: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> RuleResult:
    """
    Check 2: Duplicate Detection.
    Normalizes invoice number (case and whitespace) and compares against existing claims in SQLite.
    Also checks for identical merchant, amount, and expense date.
    Duplicate found -> REJECTED.
    """
    clean_inv = str(invoice_number or "").strip().upper()
    clean_merchant = str(merchant_name or "").strip()
    exp_date_obj = to_date_object(expense_date)
    exp_date_str = str(exp_date_obj) if exp_date_obj else ""

    # 1. Check exact normalized invoice number match (if invoice_number is non-empty)
    if len(clean_inv) >= 3:
        sql = """
        SELECT id, claim_reference, merchant_name, amount, expense_date, status, invoice_number
        FROM expense_claims
        WHERE (
            (invoice_number IS NOT NULL AND TRIM(invoice_number) != '' AND UPPER(TRIM(invoice_number)) = ?)
            OR description LIKE ?
        )
        AND (? IS NULL OR id != ?)
        LIMIT 1
        """
        match = fetch_one(sql, (clean_inv, f"%[{clean_inv}]%", current_claim_id, current_claim_id), db_path=db_path)
        if match:
            return RuleResult(
                name="Duplicate Detection",
                status=RULE_REJECTED,
                passed=False,
                reason=(
                    f"Duplicate invoice number '{clean_inv}' matches existing claim {match['claim_reference']} "
                    f"({match['merchant_name']}, {CURRENCY_SYMBOL} {float(match['amount']):,.2f} on {match['expense_date']})."
                ),
                details={"duplicate_claim_id": match["id"], "claim_reference": match["claim_reference"], "matched_by": "invoice_number"},
            )

    # 2. Check identical merchant, amount, and date match
    if clean_merchant and amount > 0 and exp_date_str:
        sql_dup = """
        SELECT id, claim_reference, merchant_name, amount, expense_date, status
        FROM expense_claims
        WHERE merchant_name = ? AND amount = ? AND expense_date = ?
        AND (? IS NULL OR id != ?)
        LIMIT 1
        """
        match = fetch_one(sql_dup, (clean_merchant, amount, exp_date_str, current_claim_id, current_claim_id), db_path=db_path)
        if match:
            return RuleResult(
                name="Duplicate Detection",
                status=RULE_REJECTED,
                passed=False,
                reason=(
                    f"Potential duplicate submission: identical merchant '{clean_merchant}', amount {CURRENCY_SYMBOL} {amount:,.2f}, "
                    f"and date ({exp_date_str}) matches existing claim {match['claim_reference']}."
                ),
                details={"duplicate_claim_id": match["id"], "claim_reference": match["claim_reference"], "matched_by": "merchant_amount_date"},
            )

    return RuleResult(
        name="Duplicate Detection",
        status=RULE_PASSED,
        passed=True,
        reason="No duplicate claim records found in database.",
        details={"checked_invoice_number": clean_inv},
    )


def verify_expiry(
    expense_date: Any,
    validity_days: int = CLAIM_VALIDITY_DAYS,
    reference_date: Optional[date] = None,
) -> RuleResult:
    """
    Check 3: Expiry Verification.
    Configured policy: 90 days.
    - Future date -> MANUAL_REVIEW
    - Age > 90 days -> REJECTED
    - Age <= 90 days (inclusive, exactly 90 days is valid) -> PASSED
    """
    ref_date = reference_date or date.today()
    inv_date = to_date_object(expense_date)

    if not inv_date:
        return RuleResult(
            name="Expiry Verification",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason="Invalid or missing invoice date cannot be verified for policy period.",
            details={"invoice_date": str(expense_date)},
        )

    if inv_date > ref_date:
        days_ahead = (inv_date - ref_date).days
        return RuleResult(
            name="Expiry Verification",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason=f"Future invoice date ({inv_date.strftime('%d-%m-%Y')}, {days_ahead} day(s) in future) requires verification.",
            details={"invoice_date": str(inv_date), "reference_date": str(ref_date), "days_ahead": days_ahead},
        )

    age_days = (ref_date - inv_date).days

    if age_days > validity_days:
        return RuleResult(
            name="Expiry Verification",
            status=RULE_REJECTED,
            passed=False,
            reason=f"Invoice is {age_days} days old, exceeding the permitted {validity_days}-day claim validity period.",
            details={"age_days": age_days, "validity_days": validity_days, "invoice_date": str(inv_date)},
        )

    return RuleResult(
        name="Expiry Verification",
        status=RULE_PASSED,
        passed=True,
        reason=f"Invoice date is valid and submitted within permitted {validity_days}-day period ({age_days} days old).",
        details={"age_days": age_days, "validity_days": validity_days, "invoice_date": str(inv_date)},
    )


def verify_budget(
    employee_id: int,
    claim_amount: float,
    current_claim_id: Optional[int] = None,
    claim_status: Optional[str] = None,
    current_balance: Optional[float] = None,
    monthly_budget: Optional[float] = None,
    db_path: Optional[Path] = None,
) -> RuleResult:
    """
    Check 4: Budget Verification.
    Retrieves employee's budget from SQLite, calculates previously approved expenses,
    determines available balance, and checks whether the new claim can be accommodated.
    - Amount <= remaining budget (equal is allowed) -> PASSED
    - Amount > remaining budget -> REJECTED
    """
    if current_balance is not None and monthly_budget is not None:
        balance_before = float(current_balance)
        monthly_budget = float(monthly_budget)
        emp_code = ""
    else:
        emp = fetch_one(
            "SELECT id, monthly_budget, current_balance, employee_code, full_name FROM employees WHERE id = ?",
            (employee_id,),
            db_path=db_path,
        )
        if not emp:
            return RuleResult(
                name="Budget Verification",
                status=RULE_MANUAL_REVIEW,
                passed=False,
                reason=f"Employee profile {employee_id} not found in database.",
                details={"employee_id": employee_id},
            )

        monthly_budget = float(emp["monthly_budget"] or 0.0)
        curr_bal = float(emp["current_balance"] or 0.0)
        emp_code = emp.get("employee_code", "")
        # Approved claims have already been deducted from balance in SQLite.
        # When re-auditing an already Approved claim, restore its amount to calculate balance before decision.
        balance_before = curr_bal + claim_amount if claim_status == "Approved" else curr_bal
        balance_before = max(0.0, balance_before)

    # Calculate previously approved expenses (excluding rejected or pending)
    approved_row = fetch_one(
        """
        SELECT COALESCE(SUM(amount), 0.0) as approved_sum
        FROM expense_claims
        WHERE employee_id = ? AND status = 'Approved' AND (? IS NULL OR id != ?)
        """,
        (employee_id, current_claim_id, current_claim_id),
        db_path=db_path,
    )
    previously_approved = float(approved_row["approved_sum"] if approved_row else 0.0)

    if claim_amount <= balance_before:
        remaining_after = balance_before - claim_amount
        return RuleResult(
            name="Budget Verification",
            status=RULE_PASSED,
            passed=True,
            reason=(
                f"Claim amount ({CURRENCY_SYMBOL} {claim_amount:,.2f}) is within available balance "
                f"({CURRENCY_SYMBOL} {balance_before:,.2f}). Remaining balance after approval: {CURRENCY_SYMBOL} {remaining_after:,.2f}."
            ),
            details={
                "monthly_budget": monthly_budget,
                "balance_before": balance_before,
                "previously_approved": previously_approved,
                "claim_amount": claim_amount,
                "remaining_after": remaining_after,
            },
        )

    # Over budget -> REJECTED
    overspend = claim_amount - balance_before
    return RuleResult(
        name="Budget Verification",
        status=RULE_REJECTED,
        passed=False,
        reason=(
            f"Claim amount ({CURRENCY_SYMBOL} {claim_amount:,.2f}) exceeds available budget balance "
            f"({CURRENCY_SYMBOL} {balance_before:,.2f}) by {CURRENCY_SYMBOL} {overspend:,.2f}."
        ),
        details={
            "monthly_budget": monthly_budget,
            "balance_before": balance_before,
            "previously_approved": previously_approved,
            "claim_amount": claim_amount,
            "overspend": overspend,
        },
    )


def verify_amount_threshold(
    claim_amount: float,
    threshold: float = MANUAL_REVIEW_THRESHOLD,
) -> RuleResult:
    """
    Check 5: High-Value Claim Policy Threshold (₹25,000).
    Claims exceeding threshold require administrator manual review.
    Does NOT override rejection conditions (duplicate, expired, over-budget).
    """
    if claim_amount > threshold:
        return RuleResult(
            name="High-Value Policy Threshold",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason=f"Claim amount ({CURRENCY_SYMBOL} {claim_amount:,.2f}) exceeds the {CURRENCY_SYMBOL} {threshold:,.2f} manual review threshold.",
            details={"claim_amount": claim_amount, "threshold": threshold},
        )

    return RuleResult(
        name="High-Value Policy Threshold",
        status=RULE_PASSED,
        passed=True,
        reason=f"Claim amount is within standard automatic review limit ({CURRENCY_SYMBOL} {threshold:,.2f}).",
        details={"claim_amount": claim_amount, "threshold": threshold},
    )


def verify_document_type(
    ocr_raw_text: Optional[str] = None,
    ocr_status: Optional[str] = "SUCCESS",
    mime_type: str = "",
) -> RuleResult:
    """
    Check 0: Document Type and Classification Check.
    Validates that the uploaded document is a genuine invoice or receipt,
    and not an Aadhaar card, PAN card, driving licence, passport, voter ID,
    student ID card, or employee ID card.

    Works only from the OCR text persisted at submission. OCR is never re-run during review,
    so a claim without stored text (one filed before OCR was active) goes to Manual Review.
    """
    from modules.common.document_validator import classify_and_validate_document, DocumentCategory
    text = (ocr_raw_text or "").strip()

    if not text:
        return RuleResult(
            name="Document Classification",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason="Document classification uncertain: No OCR text was recorded for this claim at submission.",
            details={"document_type": "Unverified", "category": "UNCLEAR_DOCUMENT"},
        )

    val = classify_and_validate_document(text, ocr_status=ocr_status or "SUCCESS", mime_type=mime_type)
    if val.category == DocumentCategory.IDENTITY_DOCUMENT:
        return RuleResult(
            name="Document Classification",
            status=RULE_REJECTED,
            passed=False,
            reason=f"Invalid document: {val.document_type_name} detected. Only genuine expense invoices or receipts are permitted.",
            details={"document_type": val.document_type_name, "category": val.category.value, "signals": val.detected_id_signals},
        )
    if val.category == DocumentCategory.NON_INVOICE:
        return RuleResult(
            name="Document Classification",
            status=RULE_REJECTED,
            passed=False,
            reason=f"Invalid document: {val.document_type_name} detected.",
            details={"document_type": val.document_type_name, "category": val.category.value, "signals": val.detected_non_invoice_signals},
        )
    if val.category == DocumentCategory.UNCLEAR_DOCUMENT or not val.is_valid:
        return RuleResult(
            name="Document Classification",
            status=RULE_MANUAL_REVIEW,
            passed=False,
            reason="Document classification uncertain: Document contains insufficient invoice evidence for automated verification.",
            details={"document_type": val.document_type_name, "category": val.category.value, "signals": val.detected_invoice_signals},
        )
    return RuleResult(
        name="Document Classification",
        status=RULE_PASSED,
        passed=True,
        reason=f"Document verified as genuine {val.document_type_name.lower()}.",
        details={"document_type": val.document_type_name, "signals": val.detected_invoice_signals},
    )
