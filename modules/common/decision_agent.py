"""
Decision Agent Module
Consumes verification rule outputs and OCR evaluation metrics to produce an explainable,
policy-governed audit recommendation: APPROVE, MANUAL REVIEW, or REJECT.

Strict Rule Priorities:
1. Duplicate invoice detected -> REJECT
2. Expired invoice (> 90 days) -> REJECT
3. Claim amount exceeding remaining budget -> REJECT
4. Missing mandatory invoice fields -> MANUAL REVIEW
5. Unclear, partial or low-confidence OCR extraction -> MANUAL REVIEW
6. Future or unverified invoice date -> MANUAL REVIEW
7. High-value claim exceeding policy threshold (> ₹25,000) -> MANUAL REVIEW
8. All checks pass -> APPROVE

Critical Invariant:
A rejection condition is NEVER downgraded to Manual Review, even if other checks are uncertain.
"""

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

from config import (
    MANUAL_REVIEW_THRESHOLD,
    MIN_OCR_CONFIDENCE_THRESHOLD,
)
from modules.common.verification_rules import (
    RuleResult,
    RULE_PASSED,
    RULE_MANUAL_REVIEW,
    RULE_REJECTED,
)


# Standardized Decision Recommendation Labels
DECISION_APPROVE = "Approve"
DECISION_MANUAL_REVIEW = "Manual Review"
DECISION_REJECT = "Reject"


@dataclass
class DecisionResult:
    """Structured audit recommendation produced by DecisionAgent."""
    recommendation: str  # Approve, Manual Review, Reject
    reasons: List[str]
    verification_statuses: Dict[str, str]
    evidence: Dict[str, Any]
    timestamp: str
    claim_id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "recommendation": self.recommendation,
            "reasons": self.reasons,
            "verification_statuses": self.verification_statuses,
            "evidence": self.evidence,
            "timestamp": self.timestamp,
            "claim_id": self.claim_id,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), default=str)


class DecisionAgent:
    """Rule-based Decision Agent coordinating compliance checks into auditable decisions."""

    def __init__(
        self,
        manual_review_threshold: float = MANUAL_REVIEW_THRESHOLD,
        min_ocr_confidence: float = MIN_OCR_CONFIDENCE_THRESHOLD,
    ):
        self.manual_review_threshold = manual_review_threshold
        self.min_ocr_confidence = min_ocr_confidence

    def evaluate(
        self,
        invoice_check: RuleResult,
        duplicate_check: RuleResult,
        expiry_check: RuleResult,
        budget_check: RuleResult,
        ocr_quality: Optional[Dict[str, Any]] = None,
        threshold_check: Optional[RuleResult] = None,
        doc_type_check: Optional[RuleResult] = None,
        claim_id: Optional[int] = None,
    ) -> DecisionResult:
        """
        Evaluate all verification rule results and return a structured DecisionResult.
        Adheres to strict decision priority ordering.
        """
        statuses = {
            "invoice_completeness": invoice_check.status,
            "duplicate_detection": duplicate_check.status,
            "expiry_verification": expiry_check.status,
            "budget_verification": budget_check.status,
        }
        if threshold_check:
            statuses["amount_threshold"] = threshold_check.status
        if doc_type_check:
            statuses["document_classification"] = doc_type_check.status

        ocr_status = (ocr_quality or {}).get("status", "SUCCESS")
        ocr_conf = float((ocr_quality or {}).get("confidence", 100.0) or 0.0)
        statuses["ocr_quality"] = ocr_status

        evidence = {
            "invoice_check_details": invoice_check.details,
            "duplicate_check_details": duplicate_check.details,
            "expiry_check_details": expiry_check.details,
            "budget_check_details": budget_check.details,
            "ocr_confidence": ocr_conf,
            "ocr_status": ocr_status,
        }
        if threshold_check:
            evidence["threshold_details"] = threshold_check.details
        if doc_type_check:
            evidence["document_classification_details"] = doc_type_check.details

        rejection_reasons = []
        review_reasons = []

        # -------------------------------------------------------------------
        # 1. PRIORITY 1: REJECTION CHECKS
        # -------------------------------------------------------------------
        # Priority 1A: Invalid document type (identity card / non-invoice)
        if doc_type_check and doc_type_check.status == RULE_REJECTED:
            rejection_reasons.append(doc_type_check.reason)

        # Priority 1B: Duplicate claim
        if duplicate_check.status == RULE_REJECTED:
            rejection_reasons.append(duplicate_check.reason)

        # Priority 1C: Expired claim (> 90 days old)
        if expiry_check.status == RULE_REJECTED:
            rejection_reasons.append(expiry_check.reason)

        # Priority 1D: Over budget (claim > remaining balance)
        if budget_check.status == RULE_REJECTED:
            rejection_reasons.append(budget_check.reason)

        # If ANY rejection condition is met, result MUST be REJECT.
        if rejection_reasons:
            return DecisionResult(
                recommendation=DECISION_REJECT,
                reasons=rejection_reasons,
                verification_statuses=statuses,
                evidence=evidence,
                timestamp=datetime.now(timezone.utc).isoformat(),
                claim_id=claim_id,
            )

        # -------------------------------------------------------------------
        # 2. PRIORITY 2: MANUAL REVIEW CHECKS
        # -------------------------------------------------------------------
        # Priority 2A: Missing mandatory fields
        if invoice_check.status == RULE_MANUAL_REVIEW:
            review_reasons.append(invoice_check.reason)

        # Priority 2B: Unclear, partial or low-confidence OCR
        if ocr_quality and ocr_status not in ("MANUAL", "NONE", "NOT_CONFIGURED", "Pending", None):
            if ocr_status in ("FAILED", "PARTIAL", "UNAVAILABLE"):
                msg = ocr_quality.get("error") or f"OCR extraction returned {ocr_status} status. User manual verification required."
                review_reasons.append(msg)
            elif 0 < ocr_conf < self.min_ocr_confidence:
                review_reasons.append(
                    f"OCR recognition confidence ({ocr_conf}%) is below minimum quality threshold ({self.min_ocr_confidence}%)."
                )

        # Priority 2C: Future or invalid invoice date
        if expiry_check.status == RULE_MANUAL_REVIEW:
            review_reasons.append(expiry_check.reason)

        # Priority 2D: High-value claim threshold (> ₹25,000)
        if threshold_check and threshold_check.status == RULE_MANUAL_REVIEW:
            review_reasons.append(threshold_check.reason)

        # Priority 2E: Budget check warning (e.g. employee profile unlinked)
        if budget_check.status == RULE_MANUAL_REVIEW:
            review_reasons.append(budget_check.reason)

        # Priority 2F: Document classification uncertain (unclear scan or weak signals)
        if doc_type_check and doc_type_check.status == RULE_MANUAL_REVIEW:
            review_reasons.append(doc_type_check.reason)

        # If any manual review trigger exists, return MANUAL REVIEW
        if review_reasons:
            return DecisionResult(
                recommendation=DECISION_MANUAL_REVIEW,
                reasons=review_reasons,
                verification_statuses=statuses,
                evidence=evidence,
                timestamp=datetime.now(timezone.utc).isoformat(),
                claim_id=claim_id,
            )

        # -------------------------------------------------------------------
        # 3. PRIORITY 3: ALL CHECKS PASSED -> APPROVE
        # -------------------------------------------------------------------
        return DecisionResult(
            recommendation=DECISION_APPROVE,
            reasons=["All compliance and audit verification checks passed successfully."],
            verification_statuses=statuses,
            evidence=evidence,
            timestamp=datetime.now(timezone.utc).isoformat(),
            claim_id=claim_id,
        )

