"""
Invoice Details Page (employees only)
Reference Screen 2: invoice preview on the left, invoice details on the right, Run Audit button.

The form is pre-filled from the Tesseract OCR result of the validated document. A value OCR
could not read stays empty for the employee to enter: nothing is defaulted, and what was read
and what was submitted are both persisted for Admin Review.
"""

from datetime import date
from html import escape
import streamlit as st

try:
    from config import EXPENSE_CATEGORIES, CURRENCY_SYMBOL, SUPPORTED_CURRENCIES
    from database.models import submit_expense_claim
    from database.db_connection import log_activity
    from authentication.authorization import AuthorizationError, require_employee
    from authentication.login import get_owned_active_audit
    from modules.common.invoice_upload import render_invoice_preview
    from modules.common.ui import page_header, banner, kv_rows, render_html
except ImportError:
    from expense_audit_system.config import EXPENSE_CATEGORIES, CURRENCY_SYMBOL, SUPPORTED_CURRENCIES
    from expense_audit_system.database.models import submit_expense_claim
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.authentication.authorization import AuthorizationError, require_employee
    from expense_audit_system.authentication.login import get_owned_active_audit
    from expense_audit_system.modules.invoice_upload import render_invoice_preview
    from expense_audit_system.modules.ui import page_header, banner, kv_rows, render_html


# Widget bounds. Widened when OCR reads a value beyond them, since Streamlit raises on an
# out-of-range initial value and the rules, not the form, decide what a bad value means.
EARLIEST_INVOICE_DATE = date(1990, 1, 1)
MAX_CLAIM_AMOUNT = 500000.00


def render_extracted_details_page(user: dict) -> None:
    """Render Reference Screen 2: Invoice Details."""
    try:
        require_employee(user.get("id"))
    except AuthorizationError as exc:
        st.error(f"⛔ Access denied: {exc}")
        return

    # Only a draft created by the currently authenticated user is ever used
    audit_data = get_owned_active_audit(user)

    if not audit_data:
        page_header("Invoice Details")
        banner("No invoice is queued yet. Upload an invoice from the Upload Invoice page first.", tone="info")
        if st.button("Go to Upload Invoice", type="primary", icon=":material/arrow_back:"):
            st.session_state["current_page"] = "Upload Invoice"
            st.rerun()
        return

    # Only a document positively validated at upload may reach this form
    if audit_data.get("is_valid_document") is not True:
        page_header("Invoice Details")
        banner("Invalid document. Please upload a genuine expense invoice or receipt.", tone="danger")
        if st.button("Back to Upload", type="primary", icon=":material/arrow_back:"):
            st.session_state.pop("active_audit", None)
            st.session_state["current_page"] = "Upload Invoice"
            st.rerun()
        return

    page_header("Invoice Details")

    ocr_status = audit_data.get("ocr_status", "MANUAL")
    ocr_conf = float(audit_data.get("ocr_confidence") or 0.0)

    if ocr_status in ("SUCCESS", "PARTIAL") and ocr_conf > 0:
        banner(
            f"<strong>Invoice text extracted.</strong> Tesseract Recognition Score: <strong>{ocr_conf:.1f}%</strong>. "
            "Please verify and edit any details below before submission.",
            tone="info",
        )
    else:
        banner(
            "<strong>Invoice uploaded and stored securely.</strong> Please enter the invoice details below.",
            tone="success",
        )

    missing_fields = audit_data.get("ocr_missing_fields") or []
    if missing_fields:
        banner(
            f"<strong>Not found on the document:</strong> {escape(', '.join(missing_fields))}. "
            "Please enter these exactly as printed.",
            tone="warning",
        )
    for warning in audit_data.get("ocr_warnings") or []:
        banner(escape(str(warning)), tone="warning")

    col_preview, col_fields = st.columns([1, 1.1])

    with col_preview, st.container(border=True, key="card_preview"):
        render_html(
            '<div class="card-header-bar"><h3 class="card-title">Invoice Document</h3>'
            f'<span class="file-tag">{escape(audit_data.get("original_filename", "invoice"))}</span></div>'
        )
        render_invoice_preview(
            stored_filename=audit_data["stored_filename"],
            original_name=audit_data["original_filename"],
            mime_type=audit_data["mime_type"],
        )
        render_html(
            f'<div class="card-footnote">Claimant: <strong>{escape(audit_data.get("employee_name", "Employee"))}</strong> '
            f'({escape(audit_data.get("employee_code", ""))}) · {escape(audit_data.get("department", ""))}</div>'
        )

    with col_fields, st.container(border=True, key="card_metadata"):
        if ocr_status in ("SUCCESS", "PARTIAL") and ocr_conf > 0:
            render_html('<h3 class="card-title">Extracted Invoice Details</h3>')
            st.caption("Values extracted via Tesseract OCR. You can review and correct any fields before running the audit.")
        else:
            render_html('<h3 class="card-title">Invoice Details</h3>')
            st.caption("Enter the values exactly as printed on the invoice.")
        details_slot = st.empty()

        with st.expander("Enter invoice details", icon=":material/edit:", expanded=True):
            inv_number = st.text_input(
                "Invoice Number *",
                value=audit_data.get("invoice_number", ""),
                placeholder="e.g. INV-2026-0042",
            )
            raw_date_val = audit_data.get("invoice_date")
            init_date = raw_date_val if isinstance(raw_date_val, date) else None
            inv_date = st.date_input(
                "Invoice Date *",
                value=init_date,
                min_value=min(EARLIEST_INVOICE_DATE, init_date or EARLIEST_INVOICE_DATE),
                max_value=max(date.today(), init_date or date.today()),
                format="DD-MM-YYYY",
            )
            vendor_name = st.text_input(
                "Vendor Name *",
                value=audit_data.get("vendor_name", ""),
                placeholder="Merchant / vendor as printed on the invoice",
            )
            current_cat = audit_data.get("category")
            cat_idx = EXPENSE_CATEGORIES.index(current_cat) if current_cat in EXPENSE_CATEGORIES else None
            category = st.selectbox(
                "Expense Category *",
                EXPENSE_CATEGORIES,
                index=cat_idx,
                placeholder="Select a category",
            )
            current_currency = audit_data.get("currency")
            currency = st.selectbox(
                "Currency *",
                SUPPORTED_CURRENCIES,
                index=SUPPORTED_CURRENCIES.index(current_currency) if current_currency in SUPPORTED_CURRENCIES else None,
                placeholder="Select the invoice currency",
            )
            raw_amt_val = audit_data.get("amount")
            init_amt = float(raw_amt_val) if raw_amt_val is not None and float(raw_amt_val) >= 1 else None
            claim_amount = st.number_input(
                f"Claim Amount ({CURRENCY_SYMBOL}) *",
                min_value=1.00,
                max_value=max(MAX_CLAIM_AMOUNT, init_amt or MAX_CLAIM_AMOUNT),
                value=init_amt,
                step=50.0,
                placeholder="Total amount on the invoice",
            )
            description = st.text_input(
                "Business Purpose",
                value=audit_data.get("description", ""),
            )

        details_slot.markdown(
            kv_rows([
                ("Invoice Number", escape(inv_number or "—")),
                ("Invoice Date", inv_date.strftime("%d-%m-%Y") if inv_date else "—"),
                ("Vendor Name", escape(vendor_name or "—")),
                ("Expense Category", escape(category or "—")),
                ("Currency", escape(currency or "—")),
                ("Claim Amount", f"{CURRENCY_SYMBOL} {float(claim_amount):,.2f}" if claim_amount else "—"),
            ]),
            unsafe_allow_html=True,
        )

    banner(
        'Please verify the invoice details. If everything looks correct, click '
        '<strong>"Run Audit"</strong> to submit the claim.',
        tone="info",
    )

    back_col, _, btn_col = st.columns([1, 2, 1])
    with back_col:
        if st.button("Back to Upload", icon=":material/arrow_back:", width="stretch"):
            st.session_state["current_page"] = "Upload Invoice"
            st.rerun()
    with btn_col:
        run_audit_btn = st.button("Run Audit", type="primary", width="stretch")

    if run_audit_btn:
        if not (inv_number or "").strip():
            st.error("⚠️ Please provide the Invoice Number.")
        elif not inv_date:
            st.error("⚠️ Please provide a valid Invoice Date.")
        elif not (vendor_name or "").strip():
            st.error("⚠️ Please provide the Vendor Name.")
        elif not category:
            st.error("⚠️ Please select an Expense Category.")
        elif not currency:
            st.error("⚠️ Please select the invoice Currency.")
        elif not claim_amount or claim_amount <= 0:
            st.error("⚠️ Please enter a valid claim amount (greater than zero).")
        else:
            # Build traceability payload comparing OCR extracted fields vs submitted fields
            import json
            ocr_f = audit_data.get("ocr_extracted_fields") or {}
            inv_src = "OCR_EXTRACTED" if ocr_f.get("invoice_number") and str(ocr_f.get("invoice_number")).strip() == inv_number.strip() else ("EMPLOYEE_CORRECTED" if ocr_f.get("invoice_number") else "MANUAL_ENTRY")
            date_src = "OCR_EXTRACTED" if ocr_f.get("invoice_date") and str(ocr_f.get("invoice_date"))[:10] == inv_date.strftime("%Y-%m-%d") else ("EMPLOYEE_CORRECTED" if ocr_f.get("invoice_date") else "MANUAL_ENTRY")
            vendor_src = "OCR_EXTRACTED" if ocr_f.get("vendor_name") and str(ocr_f.get("vendor_name")).strip().lower() == vendor_name.strip().lower() else ("EMPLOYEE_CORRECTED" if ocr_f.get("vendor_name") else "MANUAL_ENTRY")
            cat_src = "OCR_EXTRACTED" if ocr_f.get("category") and ocr_f.get("category") == category else ("EMPLOYEE_CORRECTED" if ocr_f.get("category") else "MANUAL_ENTRY")
            amt_src = "OCR_EXTRACTED" if (ocr_f.get("amount") is not None and abs(float(ocr_f.get("amount")) - float(claim_amount)) < 0.01) else ("EMPLOYEE_CORRECTED" if ocr_f.get("amount") is not None else "MANUAL_ENTRY")

            currency_src = "OCR_EXTRACTED" if ocr_f.get("currency") == currency else ("EMPLOYEE_CORRECTED" if ocr_f.get("currency") else "MANUAL_ENTRY")

            field_sources = {
                "currency": currency_src,
                "invoice_number": inv_src,
                "invoice_date": date_src,
                "vendor_name": vendor_src,
                "category": cat_src,
                "amount": amt_src,
            }

            traceability_payload = {
                "ocr_extracted": ocr_f,
                "submitted_values": {
                    "invoice_number": inv_number.strip(),
                    "invoice_date": inv_date.strftime("%Y-%m-%d"),
                    "vendor_name": vendor_name.strip(),
                    "category": category,
                    "amount": float(claim_amount),
                    "currency": currency,
                },
                "field_sources": field_sources,
                "field_evidence": audit_data.get("field_evidence", {}),
                "ocr_engine": audit_data.get("ocr_engine"),
                "ocr_warnings": audit_data.get("ocr_warnings", []),
                "document_validation": audit_data.get("document_validation", {}),
            }
            traceability_json_str = json.dumps(traceability_payload)

            # Update active audit payload
            audit_data["invoice_number"] = inv_number.strip()
            audit_data["invoice_date"] = inv_date
            audit_data["vendor_name"] = vendor_name.strip()
            audit_data["category"] = category
            audit_data["currency"] = currency
            audit_data["amount"] = float(claim_amount)
            audit_data["description"] = description.strip()
            audit_data["extracted_fields_json"] = traceability_json_str
            audit_data["field_sources"] = field_sources

            if audit_data.get("claim_id"):
                # Already submitted from this upload; just show the results again
                st.session_state["current_page"] = "Audit Results"
                st.rerun()

            # Persist claim record in SQLite database.
            try:
                claim_record = submit_expense_claim(
                    actor_user_id=user["id"],
                    requested_employee_id=audit_data["employee_id"],
                    category=category,
                    amount=float(claim_amount),
                    expense_date=inv_date,
                    merchant_name=vendor_name.strip(),
                    description=f"[{inv_number.strip()}] {description.strip()}",
                    invoice_path=audit_data["stored_filename"],
                    invoice_filename=audit_data["original_filename"],
                    invoice_file_size=audit_data["file_size"],
                    invoice_mime_type=audit_data["mime_type"],
                    currency=currency,
                    invoice_number=inv_number.strip(),
                    ocr_status=audit_data.get("ocr_status"),
                    ocr_confidence=audit_data.get("ocr_confidence"),
                    ocr_raw_text=audit_data.get("ocr_raw_text"),
                    document_validation_status=audit_data.get("document_category"),
                    extracted_fields_json=traceability_json_str,
                )
            except (AuthorizationError, ValueError) as exc:
                st.session_state.pop("active_audit", None)
                st.error(f"⚠️ Claim not submitted: {exc}")
                return

            audit_data["claim_id"] = claim_record["id"]
            audit_data["claim_reference"] = claim_record["claim_reference"]

            log_activity(
                user["id"],
                "AUDIT_INITIATED",
                f"Audit initiated for claim {claim_record['claim_reference']} "
                f"({vendor_name.strip()} - {CURRENCY_SYMBOL}{float(claim_amount):,.2f})",
            )

            st.session_state["active_audit"] = audit_data
            st.session_state["current_page"] = "Audit Results"
            st.rerun()
