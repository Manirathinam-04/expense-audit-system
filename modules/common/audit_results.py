"""
Audit Results Page
Reference Screen 3: four agent cards (Invoice, Duplicate, Expiry, Budget), Budget Summary
with Remaining Budget box, Detected Issues, the Automated Audit Recommendation and
the Administrator's final decision (kept separate from the automated recommendation).

Role behaviour:
- Employee: can only open their own claims; sees status, decision date and the rejection reason.
- Admin: can open any claim, preview its invoice and record the final decision.
  A rejection always requires a reason (validated in the UI and in update_claim_status).

The four "agent" cards are deterministic rule-based checks. Everything shown here comes from
what was persisted at submission: this page never runs OCR. The expiry rule uses the date
printed on the document whenever OCR read one, even if the employee entered a different date.
"""

import json
from datetime import date, datetime
from html import escape
from typing import Optional
import streamlit as st

try:
    from config import CURRENCY_SYMBOL
    from database.models import (
        get_claim_by_id,
        get_employee_by_user_id,
        get_claims_by_employee,
        update_claim_status,
        get_all_claims,
        ClaimUpdateError,
        RejectionReasonRequiredError,
        FINAL_CLAIM_STATUSES,
        MAX_REMARKS_LENGTH,
        update_claim_audit_results,
    )
    from config import CLAIM_VALIDITY_DAYS
    from modules.common.verification_rules import (
        verify_invoice_completeness,
        verify_duplicate_claim,
        verify_expiry,
        verify_budget,
        verify_amount_threshold,
        verify_document_type,
        RULE_PASSED,
        RULE_MANUAL_REVIEW,
        RULE_REJECTED,
    )
    from modules.common.decision_agent import (
        DecisionAgent,
        DECISION_APPROVE,
        DECISION_MANUAL_REVIEW,
        DECISION_REJECT,
    )
    from database.db_connection import fetch_one
    from authentication.authorization import AuthorizationError
    from authentication.login import get_owned_active_audit
    from modules.common.invoice_upload import render_claim_invoice
    from modules.common.ui import (
        page_header, banner, icon, icon_circle, kv_rows, render_html, status_pill, status_label, money,
    )
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL
    from expense_audit_system.database.models import (
        get_claim_by_id,
        get_employee_by_user_id,
        get_claims_by_employee,
        update_claim_status,
        get_all_claims,
        ClaimUpdateError,
        RejectionReasonRequiredError,
        FINAL_CLAIM_STATUSES,
        MAX_REMARKS_LENGTH,
    )
    from expense_audit_system.database.db_connection import fetch_one
    from expense_audit_system.authentication.authorization import AuthorizationError
    from expense_audit_system.authentication.login import get_owned_active_audit
    from expense_audit_system.modules.invoice_upload import render_claim_invoice
    from expense_audit_system.modules.ui import (
        page_header, banner, icon, icon_circle, kv_rows, render_html, status_pill, status_label, money,
    )

DECISION_FLASH_KEY = "decision_flash"
REJECTION_REASON_REQUIRED_MSG = "A rejection reason is required. Please explain why the claim is rejected."

# Which administrator decision "agrees" with which automated recommendation
_REC_TO_STATUS = {"Approve": "Approved", "Reject": "Rejected", "Manual Review": "Manual Review"}


def _render_final_decision_card(claim: dict, rec_label: str) -> None:
    """Read-only card for a claim that already carries a final administrator decision."""
    final = status_label(claim["status"])
    agrees = _REC_TO_STATUS.get(rec_label) == final
    comparison = (
        f'<div class="card-footnote">The administrator decision matches the automated '
        f'recommendation (<strong>{escape(rec_label)}</strong>).</div>'
        if agrees else
        f'<div class="card-footnote"><strong>Administrator override:</strong> the automated audit '
        f'recommended <strong>{escape(rec_label)}</strong>; the final decision of the administrator is '
        f'<strong>{escape(final)}</strong>. The administrator decision is the binding outcome.</div>'
    )
    decided_at = str(claim.get("reviewed_at") or "—")
    render_html(
        f"""<div class="content-card">
            <div class="card-header-bar" style="margin-bottom:8px;">
                <h3 class="card-title">Administrator Final Decision</h3>{status_pill(claim['status'])}
            </div>
            {kv_rows([
                ("Final Status", escape(final)),
                ("Admin Remarks", escape(claim.get("admin_remarks") or "—")),
                ("Reviewed By", escape(claim.get("reviewer_username") or "—")),
                ("Decision Date", escape(decided_at) + (" (UTC)" if claim.get("reviewed_at") else "")),
                ("Automated Recommendation", escape(rec_label)),
            ])}
            {comparison}
            <div class="card-footnote">This decision is final and can no longer be changed from this screen.</div>
        </div>"""
    )


def _render_employee_status_card(claim: dict) -> None:
    """Employee view of the decision on their own claim (status, reason, decision date)."""
    status = claim["status"]
    remarks = (claim.get("admin_remarks") or "").strip()
    decided = claim.get("reviewed_at")
    decided_txt = f"{escape(str(decided))} (UTC)" if decided else "—"
    if status == "Rejected":
        rows = [
            ("Status", "REJECTED"),
            ("Reason", escape(remarks or "No reason recorded")),
            ("Decision Date", decided_txt),
        ]
        note = "This claim was rejected and nothing was deducted from your balance."
    elif status == "Approved":
        rows = [
            ("Status", "APPROVED"),
            ("Admin Remarks", escape(remarks or "—")),
            ("Decision Date", decided_txt),
        ]
        note = "The approved amount has been deducted from your available balance."
    else:
        rows = [("Status", "AWAITING REVIEW")]
        if remarks:
            rows.append(("Admin Remarks", escape(remarks)))
        note = "Awaiting administrator review. You will see the decision here."
    render_html(
        '<div class="content-card">'
        '<div class="card-header-bar" style="margin-bottom:8px;">'
        f'<h3 class="card-title">Claim Status</h3>{status_pill(status)}</div>'
        f"{kv_rows(rows)}"
        f'<div class="card-footnote">{note}</div>'
        "</div>"
    )


def _to_date(value) -> Optional[date]:
    """Parse a stored date. An unreadable date stays None so the rules can flag it."""
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _load_evidence(claim: dict) -> dict:
    """The OCR evidence persisted with the claim. Empty for claims filed before OCR was active."""
    try:
        evidence = json.loads(claim.get("extracted_fields_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return evidence if isinstance(evidence, dict) else {}


def _run_checks(claim: dict) -> dict:
    """Run the verification rules and DecisionAgent for one claim."""
    vendor = (claim.get("merchant_name") or "").strip()
    amount = float(claim["amount"])
    inv_date = _to_date(claim["expense_date"])
    monthly_budget = float(claim.get("monthly_budget") or 0)
    balance = float(claim.get("current_balance") or 0)
    # An approved claim has already been deducted; audit it against the balance before approval
    balance_before = balance + amount if claim.get("status") == "Approved" else balance

    # 1. Invoice Completeness Check
    inv_data = {
        "invoice_number": claim.get("invoice_number") or "",
        "invoice_date": inv_date,
        "vendor_name": vendor,
        "merchant_name": vendor,
        "amount": amount,
        "currency": claim.get("currency") or "INR",
        "description": claim.get("description") or "",
        "claim_reference": claim.get("claim_reference") or "",
    }
    invoice_res = verify_invoice_completeness(inv_data)

    # 2. Duplicate Detection
    dup_res = verify_duplicate_claim(
        invoice_number=claim.get("invoice_number") or "",
        merchant_name=vendor,
        amount=amount,
        expense_date=inv_date,
        current_claim_id=claim.get("id"),
    )

    # 3. Expiry Check (90-day validity window), on the date printed on the document
    printed_date = _to_date((_load_evidence(claim).get("ocr_extracted") or {}).get("invoice_date"))
    expiry_res = verify_expiry(printed_date or inv_date, validity_days=CLAIM_VALIDITY_DAYS)
    if printed_date and inv_date and printed_date != inv_date:
        expiry_res.reason += (
            f" The date printed on the invoice ({printed_date.strftime('%d-%m-%Y')}) was used, "
            f"not the entered date ({inv_date.strftime('%d-%m-%Y')})."
        )

    # 4. Budget Verification
    budget_res = verify_budget(
        employee_id=claim["employee_id"],
        claim_amount=amount,
        current_balance=balance_before,
        monthly_budget=monthly_budget,
    )

    # 5. Amount Threshold Check (Policy > ₹25,000 threshold triggers Manual Review)
    threshold_res = verify_amount_threshold(amount)

    # 6. Document Type Check (Valid invoice/receipt vs Identity document/Non-invoice)
    doc_type_res = verify_document_type(
        ocr_raw_text=claim.get("ocr_raw_text"),
        ocr_status=claim.get("ocr_status"),
        mime_type=claim.get("invoice_mime_type") or "",
    )

    # Evaluate with DecisionAgent
    agent = DecisionAgent()
    ocr_quality = {
        "status": claim.get("ocr_status") or "MANUAL",
        "confidence": float(claim.get("ocr_confidence") or 0.0),
    }
    decision = agent.evaluate(
        invoice_check=invoice_res,
        duplicate_check=dup_res,
        expiry_check=expiry_res,
        budget_check=budget_res,
        ocr_quality=ocr_quality,
        threshold_check=threshold_res,
        doc_type_check=doc_type_res,
        claim_id=claim.get("id"),
    )

    # Update SQLite database audit trail. A decided claim keeps the recommendation it was decided on.
    if claim.get("id") and claim.get("status") not in FINAL_CLAIM_STATUSES:
        try:
            update_claim_audit_results(
                claim_id=claim["id"],
                agent_recommendation=decision.recommendation,
                agent_decision_reasons="\n".join(decision.reasons),
                audit_results_json=decision.to_json(),
                invoice_number=claim.get("invoice_number"),
            )
        except Exception:
            pass

    # Map recommendation to UI presentation
    rec_label = decision.recommendation
    if rec_label == DECISION_APPROVE:
        rec = ("Approve", "green", "check", "All verification checks passed. The claim can be approved.")
    elif rec_label == DECISION_REJECT:
        reason_summary = decision.reasons[0] if decision.reasons else "policy violation"
        rec = ("Reject", "red", "x", f"The claim cannot be approved due to {reason_summary.lower()}.")
    else:
        reason_summary = decision.reasons[0] if decision.reasons else "minor policy variance"
        rec = ("Manual Review", "amber", "alert", f"{reason_summary}. An administrator must review this claim.")

    issues = list(decision.reasons) if (not invoice_res.passed or not dup_res.passed or not expiry_res.passed or not budget_res.passed or not threshold_res.passed or not doc_type_res.passed or decision.recommendation != DECISION_APPROVE) else []

    cards = [
        (
            "Invoice Verification",
            invoice_res.passed and doc_type_res.passed,
            "Complete",
            "Invalid Document" if doc_type_res.status == RULE_REJECTED else "Incomplete",
            "red" if (invoice_res.status == RULE_REJECTED or doc_type_res.status == RULE_REJECTED) else "amber"
        ),
        ("Duplicate Check", dup_res.passed, "No Duplicate", "Duplicate Found", "red"),
        ("Expiry Check", expiry_res.passed, "Valid", "Expired" if expiry_res.status == RULE_REJECTED else "Invalid Date", "red" if expiry_res.status == RULE_REJECTED else "amber"),
        ("Budget Verification", budget_res.passed, "Within Budget", "Budget Exceeded", "red"),
    ]

    return {
        "amount": amount,
        "monthly_budget": monthly_budget,
        "balance_before": balance_before,
        "previous_claims": max(0.0, monthly_budget - balance_before),
        "remaining_after": balance_before - amount,
        "issues": issues,
        "cards": cards,
        "recommendation": rec,
        "decision": decision,
    }


def _select_claim(user: dict):
    """Return the claim to display, restricted to the user's own claims for employees."""
    is_admin = user.get("role") == "admin"

    if is_admin:
        claims = get_all_claims()
    else:
        emp = get_employee_by_user_id(user["id"])
        claims = get_claims_by_employee(emp["id"]) if emp else []

    if not claims:
        return None

    lookup = {c["id"]: c for c in claims}
    active = get_owned_active_audit(user) or {}
    default_id = active.get("claim_id") if active.get("claim_id") in lookup else claims[0]["id"]
    ids = list(lookup)

    def label(cid):
        c = lookup[cid]
        who = f"{c.get('employee_code', '')} · " if is_admin else ""
        return f"{c['claim_reference']} — {who}{c['merchant_name']} ({CURRENCY_SYMBOL} {float(c['amount']):,.2f})"

    _, sel_col = st.columns([2, 1.2])
    with sel_col:
        chosen = st.selectbox(
            "Claim" if not is_admin else "Review claim",
            ids,
            index=ids.index(default_id),
            format_func=label,
            label_visibility="collapsed",
        )
    return get_claim_by_id(chosen)




def _render_ocr_and_validation_evidence(claim: dict) -> None:
    """Render structured OCR extraction and document validation audit trail for Admin Review."""
    meta = _load_evidence(claim)
    ocr_extracted = meta.get("ocr_extracted") or {}
    field_sources = meta.get("field_sources") or {}
    field_evidence = meta.get("field_evidence") or {}
    submitted = meta.get("submitted_values") or {}
    doc_val = meta.get("document_validation") or {}

    ocr_status = str(claim.get("ocr_status") or "NOT_CONFIGURED")
    ocr_conf = float(claim.get("ocr_confidence") or 0.0)
    doc_cat = str(claim.get("document_validation_status") or doc_val.get("category") or "PENDING")
    doc_type_name = doc_val.get("document_type_name") or "Not recorded"
    engine = meta.get("ocr_engine") or "Not recorded"

    with st.container(border=True, key=f"card_ocr_audit_{claim['id']}"):
        render_html('<h3 class="card-title">OCR & Document Verification Evidence</h3>')
        st.caption("Immutable extraction audit trail persisted at claim submission. Validated against document authenticity rules.")
        if not ocr_extracted:
            banner(
                "<strong>No OCR evidence was recorded for this claim.</strong> It was filed without OCR, "
                "so its values are unverified employee entries.",
                tone="warning",
            )
        for warning in meta.get("ocr_warnings") or []:
            banner(escape(str(warning)), tone="warning")

        # Metric summary cards
        m1, m2, m3 = st.columns(3)
        with m1:
            val_tone = "green" if doc_cat == "GENUINE_INVOICE" else "red" if doc_cat in ("IDENTITY_DOCUMENT", "NON_INVOICE") else "amber"
            render_html(
                f"""<div class="remaining-box remaining-ok" style="padding: 10px; margin-bottom: 6px;">
                    <div class="remaining-label">Document Classification</div>
                    <div style="font-size: 16px; font-weight: 700; color: {'#059669' if val_tone == 'green' else '#DC2626' if val_tone == 'red' else '#D97706'};">{escape(doc_type_name)}</div>
                    <span class="status-pill pill-{val_tone}">{escape(doc_cat)}</span>
                </div>"""
            )
        with m2:
            status_tone = "green" if ocr_status == "SUCCESS" else "amber" if ocr_status == "PARTIAL" else "red" if ocr_status == "INVALID_DOCUMENT" else "gray"
            render_html(
                f"""<div class="remaining-box remaining-ok" style="padding: 10px; margin-bottom: 6px;">
                    <div class="remaining-label">OCR Status</div>
                    <div style="font-size: 16px; font-weight: 700; color: {'#059669' if status_tone == 'green' else '#DC2626' if status_tone == 'red' else '#D97706'};">{escape(ocr_status)}</div>
                    <div style="font-size: 12px; color: #64748B;">Engine: {escape(str(engine))}</div>
                </div>"""
            )
        with m3:
            conf_tone = "green" if ocr_conf >= 60.0 else "amber" if ocr_conf > 0 else "gray"
            render_html(
                f"""<div class="remaining-box remaining-ok" style="padding: 10px; margin-bottom: 6px;">
                    <div class="remaining-label">OCR Recognition Confidence</div>
                    <div style="font-size: 16px; font-weight: 700; color: {'#059669' if conf_tone == 'green' else '#D97706'};">{ocr_conf:.1f}%</div>
                    <div style="font-size: 12px; color: #64748B;">Average Word Confidence</div>
                </div>"""
            )

        # Field Extraction Traceability Comparison Table
        render_html('<div style="margin-top: 12px; margin-bottom: 6px; font-weight: 600; font-size: 14px; color: #1E293B;">Field Extraction & Correction Traceability</div>')

        def money_or_none(value):
            return f"{CURRENCY_SYMBOL} {float(value):,.2f}" if value is not None else None

        fields_display = [
            ("Invoice Number", "invoice_number", ocr_extracted.get("invoice_number"), claim.get("invoice_number")),
            ("Invoice Date", "invoice_date", ocr_extracted.get("invoice_date"), str(claim.get("expense_date"))),
            ("Vendor Name", "vendor_name", ocr_extracted.get("vendor_name"), claim.get("merchant_name")),
            ("Expense Category", "category", ocr_extracted.get("category"), claim.get("category")),
            ("Currency", "currency", ocr_extracted.get("currency"), submitted.get("currency") or claim.get("currency")),
            ("Grand Total", "amount", money_or_none(ocr_extracted.get("amount")), money_or_none(claim.get("amount"))),
        ]

        table_rows = []
        for name, key, ocr_val, sub_val in fields_display:
            src = field_sources.get(key)
            src_label = {
                "OCR_EXTRACTED": "Extracted via OCR",
                "EMPLOYEE_CORRECTED": "Employee Corrected",
                "MANUAL_ENTRY": "Manual Entry",
            }.get(src, "Not Recorded")
            src_pill = {"OCR_EXTRACTED": "pill-green", "EMPLOYEE_CORRECTED": "pill-blue", "MANUAL_ENTRY": "pill-amber"}.get(src, "pill-gray")
            line = field_evidence.get(key) or {}
            line_conf = f"{float(line['confidence']):.1f}%" if line.get("confidence") is not None else "—"
            table_rows.append(
                f"""<tr style="border-bottom: 1px solid #E2E8F0;">
                    <td style="padding: 7px 10px; font-weight: 500; color: #334155;">{escape(name)}</td>
                    <td style="padding: 7px 10px; color: #64748B;">{escape(str(ocr_val or '—'))}</td>
                    <td style="padding: 7px 10px; color: #64748B;">{line_conf}</td>
                    <td style="padding: 7px 10px; font-weight: 600; color: #0F172A;">{escape(str(sub_val or '—'))}</td>
                    <td style="padding: 7px 10px;"><span class="status-pill {src_pill}">{escape(src_label)}</span></td>
                </tr>"""
            )

        render_html(
            f"""<table style="width: 100%; border-collapse: collapse; margin-top: 4px; font-size: 13px;">
                <thead>
                    <tr style="background: #F8FAFC; border-bottom: 1px solid #CBD5E1; text-align: left;">
                        <th style="padding: 7px 10px; color: #475569;">Field Name</th>
                        <th style="padding: 7px 10px; color: #475569;">Original OCR Extracted</th>
                        <th style="padding: 7px 10px; color: #475569;">Line Confidence</th>
                        <th style="padding: 7px 10px; color: #475569;">Submitted Claim Value</th>
                        <th style="padding: 7px 10px; color: #475569;">Source Traceability</th>
                    </tr>
                </thead>
                <tbody>{''.join(table_rows)}</tbody>
            </table>"""
        )

        raw_text = (claim.get("ocr_raw_text") or "").strip()
        if raw_text:
            with st.expander("Persisted OCR text", icon=":material/notes:"):
                st.code(raw_text, language=None)

def render_audit_results_page(user: dict) -> None:
    """Render Reference Screen 3: Audit Results."""
    is_admin = user.get("role") == "admin"
    page_header(
        "Audit Review Queue" if is_admin else "My Claims",
        "Review the invoice and rule-based check results for any claim and record the final decision."
        if is_admin else "Rule-based check results, status and administrator decision for your claims.",
    )

    claim = _select_claim(user)
    if not claim:
        if is_admin:
            banner("No claims have been submitted yet.", tone="info")
        else:
            banner("No claims yet. Upload an invoice and run the audit first.", tone="info")
            if st.button("Go to Upload Invoice", type="primary", icon=":material/arrow_back:"):
                st.session_state["current_page"] = "Upload Invoice"
                st.rerun()
        return

    result = _run_checks(claim)

    # ---- 1. Agent cards ----
    for col, (title, ok, ok_text, fail_text, fail_tone) in zip(st.columns(4), result["cards"]):
        tone = "green" if ok else fail_tone
        with col:
            render_html(
                f"""
                <div class="agent-card agent-{tone}">
                    {icon_circle('check' if ok else 'alert', tone, 30)}
                    <div class="agent-title">{title}</div>
                    <div class="agent-status tone-text-{tone}">{ok_text if ok else fail_text}</div>
                </div>
                """
            )

    st.space("small")

    # ---- 2. Budget summary ----
    is_rejected = claim["status"] == "Rejected"
    # A rejected claim is never deducted, so show the actual balance instead of a projection
    remaining = result["balance_before"] if is_rejected else result["remaining_after"]
    within = remaining >= 0
    budget_pill = (
        ("pill-amber", "Not Deducted (Rejected)") if is_rejected else
        ("pill-green", "Within Budget") if within else ("pill-red", "Budget Exceeded")
    )
    with st.container(border=True, key="card_budget"):
        render_html('<h3 class="card-title">Budget Summary</h3>')
        left, right = st.columns([1.3, 1])
        with left:
            render_html(
                kv_rows([
                    ("Claim Reference", escape(claim["claim_reference"])),
                    ("Employee ID", escape(claim.get("employee_code") or "")),
                    ("Total Budget", f"{CURRENCY_SYMBOL} {result['monthly_budget']:,.2f}"),
                    ("Previous Claims", f"{CURRENCY_SYMBOL} {result['previous_claims']:,.2f}"),
                    ("Current Claim", f"{CURRENCY_SYMBOL} {result['amount']:,.2f}"),
                ])
            )
        with right:
            render_html(
                f"""
                <div class="remaining-box {'remaining-ok' if within else 'remaining-bad'}">
                    <div class="remaining-label">Remaining Budget</div>
                    <div class="remaining-value">{money(CURRENCY_SYMBOL, remaining)}</div>
                    <span class="status-pill {budget_pill[0]}">
                        {budget_pill[1]}
                    </span>
                </div>
                """
            )

    # ---- 2b. OCR & Document Evidence (Admin view & Employee verification) ----
    _render_ocr_and_validation_evidence(claim)

    st.space("small")

    # ---- 3. Submitted invoice (authorisation checked server-side) ----
    with st.expander(
        f"Submitted invoice · {claim.get('invoice_filename') or 'file'}",
        icon=":material/receipt_long:",
        expanded=is_admin,
    ):
        render_claim_invoice(user, claim["id"])

    # ---- 4. Detected issues ----
    render_html('<h3 class="section-title">Detected Issues</h3>')
    if result["issues"]:
        for issue in result["issues"]:
            render_html(f'<div class="issue-item">{icon_circle("alert", "red", 22)}<span>{escape(issue)}</span></div>')
    else:
        banner("No issues detected. The claim follows all reimbursement rules.", tone="success")

    # ---- 5. Final recommendation ----
    rec_label, rec_tone, rec_icon, rec_desc = result["recommendation"]
    render_html(
        f"""
        <div class="final-rec rec-{rec_tone}">
            {icon_circle(rec_icon, rec_tone, 40)}
            <div>
                <div class="final-rec-title">Automated Audit Recommendation</div>
                <div class="final-rec-value tone-text-{rec_tone}">{rec_label}</div>
                <div class="final-rec-desc">{rec_desc} (Rule-based checks on the entered invoice details.)</div>
            </div>
        </div>
        """
    )

    st.space("small")

    # ---- 6. Role-specific footer ----
    flash = st.session_state.pop(DECISION_FLASH_KEY, None)
    if flash and flash.get("claim_id") == claim["id"]:
        st.success(f"✓ {flash['reference']} saved as {flash['label']}.")

    if is_admin and claim["status"] in FINAL_CLAIM_STATUSES:
        # Final decision recorded: read-only, no decision form or buttons
        _render_final_decision_card(claim, rec_label)
    elif is_admin:
        with st.container(border=True, key="card_decision"):
            render_html(
                f"""<div class="card-header-bar">
                    <h3 class="card-title">Administrator Decision</h3>
                    <div>Current status: {status_pill(claim['status'])}</div>
                </div>"""
            )
            with st.form(f"admin_decision_{claim['id']}"):
                notes = st.text_input(
                    "Decision remarks",
                    value=claim.get("admin_remarks") or "",
                    max_chars=MAX_REMARKS_LENGTH,
                    placeholder="Required when rejecting. Explain the reason - the employee will see it.",
                    help="Saved on the claim with your username and the decision time, and shown to the employee",
                )
                st.caption(f"Automated recommendation: {rec_label}. A reason is mandatory for rejection.")
                b1, b2, b3 = st.columns(3)
                approve = b1.form_submit_button("Approve", type="primary", icon=":material/check_circle:", width="stretch")
                review = b2.form_submit_button("Manual Review", icon=":material/pending:", width="stretch")
                reject = b3.form_submit_button("Reject", icon=":material/cancel:", width="stretch")

            decision = "Approved" if approve else "Pending" if review else "Rejected" if reject else None
            if decision == "Rejected" and not (notes or "").strip():
                # UI-side validation; update_claim_status enforces the same rule server-side
                st.error(f"⚠️ {REJECTION_REASON_REQUIRED_MSG}")
                decision = None
            if decision:
                try:
                    update_claim_status(claim["id"], decision, user["id"], (notes or "").strip(), only_if_open=True)
                except RejectionReasonRequiredError:
                    st.error(f"⚠️ {REJECTION_REASON_REQUIRED_MSG}")
                except (ClaimUpdateError, AuthorizationError) as exc:
                    st.error(f"⚠️ Decision not saved: {exc}")
                else:
                    st.session_state[DECISION_FLASH_KEY] = {
                        "claim_id": claim["id"],
                        "reference": claim["claim_reference"],
                        "label": status_label(decision),
                    }
                    st.rerun()  # refresh immediately so the final-decision card replaces the form
    else:
        _render_employee_status_card(claim)

    if is_admin:
        if st.button("View Executive Dashboard", icon=":material/bar_chart:", width="stretch"):
            st.session_state["current_page"] = "Dashboard"
            st.rerun()
        return

    c1, c2 = st.columns(2)
    if c1.button("View Dashboard", icon=":material/bar_chart:", width="stretch"):
        st.session_state["current_page"] = "Dashboard"
        st.rerun()
    if c2.button("Audit Another Invoice", type="primary", icon=":material/add:", width="stretch"):
        st.session_state.pop("active_audit", None)
        st.session_state["current_page"] = "Upload Invoice"
        st.rerun()
