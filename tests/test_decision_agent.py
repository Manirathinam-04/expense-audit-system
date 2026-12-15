"""
Unit and Integration Tests for DecisionAgent
Verifies:
1. All checks pass -> APPROVE (TC1).
2. Duplicate invoice -> REJECT (TC2).
3. Missing mandatory fields -> MANUAL REVIEW (TC3).
4. Low OCR confidence -> MANUAL REVIEW (TC4).
5. High value claim (> ₹25,000) -> MANUAL REVIEW (TC5).
6. Expired invoice (> 90 days) -> REJECT (TC6).
7. Over-budget claim -> REJECT (TC7).
8. Strict priority ordering: rejections are NEVER downgraded to Manual Review even when
   uncertain OCR or missing fields coexist with a duplicate or expiry.
"""

from datetime import date, timedelta
import pytest

from modules.common.decision_agent import (
    DecisionAgent,
    DECISION_APPROVE,
    DECISION_MANUAL_REVIEW,
    DECISION_REJECT,
)
from modules.common.verification_rules import (
    RuleResult,
    RULE_PASSED,
    RULE_MANUAL_REVIEW,
    RULE_REJECTED,
)


@pytest.fixture
def agent():
    return DecisionAgent(manual_review_threshold=25000.0, min_ocr_confidence=60.0)


def _rule(name: str, status: str, passed: bool, reason: str = "") -> RuleResult:
    return RuleResult(name=name, status=status, passed=passed, reason=reason)


# TC1: All verification checks pass
def test_tc1_all_checks_pass_approves(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True, "Complete"),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True, "No duplicate"),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True, "Valid date"),
        budget_check=_rule("Budget Verification", RULE_PASSED, True, "Within budget"),
        ocr_quality={"status": "SUCCESS", "confidence": 85.0},
        threshold_check=_rule("Threshold Check", RULE_PASSED, True, "Under 25k"),
    )
    assert res.recommendation == DECISION_APPROVE
    assert len(res.reasons) > 0


# TC2: Duplicate invoice detected -> REJECT
def test_tc2_duplicate_invoice_rejects(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True),
        duplicate_check=_rule("Duplicate Detection", RULE_REJECTED, False, "Duplicate invoice number INV-99"),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
    )
    assert res.recommendation == DECISION_REJECT
    assert any("Duplicate" in r for r in res.reasons)


# TC3: Missing mandatory field -> MANUAL REVIEW
def test_tc3_missing_field_manual_review(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_MANUAL_REVIEW, False, "Missing vendor name"),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
    )
    assert res.recommendation == DECISION_MANUAL_REVIEW
    assert any("Missing vendor name" in r for r in res.reasons)


# TC4: Low OCR confidence -> MANUAL REVIEW
def test_tc4_low_ocr_confidence_manual_review(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
        ocr_quality={"status": "SUCCESS", "confidence": 42.5},  # Below 60%
    )
    assert res.recommendation == DECISION_MANUAL_REVIEW
    assert any("below minimum quality threshold" in r for r in res.reasons)


# TC5: High value claim (> ₹25,000) -> MANUAL REVIEW
def test_tc5_high_value_claim_manual_review(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
        threshold_check=_rule("Amount Threshold", RULE_MANUAL_REVIEW, False, "Amount 30000 exceeds threshold"),
    )
    assert res.recommendation == DECISION_MANUAL_REVIEW
    assert any("exceeds threshold" in r for r in res.reasons)


# TC6: Expired invoice (> 90 days) -> REJECT
def test_tc6_expired_invoice_rejects(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True),
        expiry_check=_rule("Expiry Verification", RULE_REJECTED, False, "Invoice is 120 days old (limit 90 days)"),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
    )
    assert res.recommendation == DECISION_REJECT
    assert any("120 days old" in r for r in res.reasons)


# TC7: Over-budget claim -> REJECT
def test_tc7_over_budget_rejects(agent):
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_PASSED, True),
        duplicate_check=_rule("Duplicate Detection", RULE_PASSED, True),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_REJECTED, False, "Claim exceeds available remaining budget by Rs. 500.00"),
    )
    assert res.recommendation == DECISION_REJECT
    assert any("exceeds available remaining budget" in r for r in res.reasons)


# Priority Rule Invariant: Rejection is never downgraded to Manual Review
def test_rejection_never_downgraded_by_ocr_or_missing_fields(agent):
    # Coexistence of duplicate (REJECT) + low OCR confidence (REVIEW) + missing field (REVIEW)
    res = agent.evaluate(
        invoice_check=_rule("Invoice Completeness", RULE_MANUAL_REVIEW, False, "Missing vendor"),
        duplicate_check=_rule("Duplicate Detection", RULE_REJECTED, False, "Duplicate invoice INV-404"),
        expiry_check=_rule("Expiry Verification", RULE_PASSED, True),
        budget_check=_rule("Budget Verification", RULE_PASSED, True),
        ocr_quality={"status": "PARTIAL", "confidence": 30.0},
    )
    assert res.recommendation == DECISION_REJECT
    assert any("Duplicate" in r for r in res.reasons)

