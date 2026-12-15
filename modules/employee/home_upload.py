"""
Home / Upload Invoice Page (employees only)
Reference Screen 1: Employee ID, drag-and-drop file upload, file preview, and Start Audit button.

Administrators review claims; they cannot upload invoices or file claims on behalf of
employees. The role is re-checked server-side against the database.

Start Audit runs Tesseract OCR and document validation. Only a document positively identified
as an invoice reaches the details page; anything else, including a failure of the OCR engine
itself, is refused here and its file deleted.
"""

from datetime import date
from html import escape
import streamlit as st

try:
    from config import CURRENCY_SYMBOL
    from database.db_connection import log_activity
    from database.models import get_employee_by_user_id
    from authentication.authorization import AuthorizationError, require_employee
    from modules.common.invoice_upload import validate_invoice_file, save_invoice_file, get_invoice_path
    from modules.common.ocr_service import process_invoice_file
    from modules.common.ui import page_header, render_html
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.database.models import get_employee_by_user_id
    from expense_audit_system.authentication.authorization import AuthorizationError, require_employee
    from expense_audit_system.modules.invoice_upload import validate_invoice_file, save_invoice_file, get_invoice_path
    from expense_audit_system.modules.common.ocr_service import process_invoice_file
    from expense_audit_system.modules.ui import page_header, render_html


OCR_UNAVAILABLE_MESSAGE = (
    "The OCR service is unavailable, so this document could not be validated and nothing was "
    "submitted. Please contact your administrator."
)


def _run_document_ocr(stored_filename: str, mime_type: str) -> dict:
    """Run OCR on a saved upload. An engine crash yields an UNAVAILABLE result, which is refused."""
    try:
        with st.spinner("Reading the document with Tesseract OCR..."):
            return process_invoice_file(get_invoice_path(stored_filename), mime_type)
    except Exception as exc:
        print(f"[OCR error] {type(exc).__name__}: {exc}")
        return {"status": "UNAVAILABLE"}


def _refuse_document(user: dict, stored_filename: str, ocr_res: dict) -> None:
    """Delete a refused upload, record the refusal and tell the employee. No claim or draft remains."""
    stored_path = get_invoice_path(stored_filename)
    if stored_path:
        stored_path.unlink(missing_ok=True)
    st.session_state.pop("active_audit", None)

    doc_val = ocr_res.get("document_validation") or {}
    is_outage = ocr_res.get("status") == "UNAVAILABLE"
    log_activity(
        user["id"],
        "OCR_UNAVAILABLE" if is_outage else "DOCUMENT_REJECTED",
        f"Upload refused: {'OCR service unavailable' if is_outage else doc_val.get('document_type_name', 'Unknown document')}",
    )
    st.error(
        OCR_UNAVAILABLE_MESSAGE if is_outage else
        doc_val.get("user_message") or "Invalid document. Please upload a genuine expense invoice or receipt."
    )


def render_home_upload_page(user: dict) -> None:
    """Render Reference Screen 1: Home / Upload Invoice."""
    try:
        require_employee(user.get("id"))
    except AuthorizationError as exc:
        st.error(f"⛔ Access denied: {exc}")
        return

    current_emp = get_employee_by_user_id(user["id"])

    page_header(
        "Employee Expense Reimbursement Audit",
        "Upload your invoice and confirm your Employee ID to start the audit process.",
        centered=True,
    )

    _, center, _ = st.columns([0.12, 1, 0.12])
    with center, st.container(border=True, key="card_upload"):
        render_html('<h3 class="card-title">1. Upload Invoice</h3>')

        if not current_emp:
            st.error("No employee profile is linked to this account. Please contact an administrator.")
            return
        st.text_input(
            "Employee ID",
            value=current_emp["employee_code"],
            disabled=True,
            help="Your authenticated employee identification",
        )
        budget_note = (
            f"{escape(str(current_emp['full_name']))} · {escape(str(current_emp['department']))} · Available balance "
            f"<strong>{CURRENCY_SYMBOL} {float(current_emp['current_balance']):,.2f}</strong>"
        )
        render_html(f'<div class="field-hint">{budget_note}</div>')

        uploaded_file = st.file_uploader(
            "Upload Invoice (JPG, PNG or PDF)",
            type=["jpg", "jpeg", "png", "pdf"],
            help="Upload a clear receipt or PDF tax invoice (max 10MB)",
        )

        if uploaded_file is not None:
            is_valid, err_msg, meta = validate_invoice_file(uploaded_file)
            if not is_valid:
                st.error(f"Validation error: {err_msg}")
            elif meta["extension"] in ["jpg", "jpeg", "png"]:
                with st.expander("Preview invoice", icon=":material/visibility:"):
                    st.image(uploaded_file, width="stretch")

        st.space("small")
        start_audit_btn = st.button("Start Audit", type="primary", width="stretch")

        if start_audit_btn:
            if uploaded_file is None:
                st.error("⚠️ Please upload an invoice receipt before starting the audit.")
            else:
                is_valid, err_msg, file_meta = validate_invoice_file(uploaded_file)
                if not is_valid:
                    st.error(f"⚠️ Validation Failed: {err_msg}")
                else:
                    claim_token = f"CLM-{date.today().strftime('%Y%m')}"
                    saved_ok, save_err, stored_filename = save_invoice_file(uploaded_file, claim_token)

                    if not saved_ok:
                        st.error(f"Storage error: {save_err}")
                    else:
                        ocr_res = _run_document_ocr(stored_filename, file_meta["mime_type"])
                        doc_val = ocr_res.get("document_validation") or {}
                        if doc_val.get("is_valid") is not True:
                            _refuse_document(user, stored_filename, ocr_res)
                            return

                        fields = ocr_res["fields"]
                        st.session_state["active_audit"] = {
                            "owner_user_id": user["id"],
                            "employee_id": current_emp["id"],
                            "employee_code": current_emp["employee_code"],
                            "employee_name": current_emp["full_name"],
                            "department": current_emp["department"],
                            "current_balance": float(current_emp["current_balance"]),
                            "monthly_budget": float(current_emp["monthly_budget"]),
                            "stored_filename": stored_filename,
                            "original_filename": file_meta["original_filename"],
                            "file_size": file_meta["size_bytes"],
                            "mime_type": file_meta["mime_type"],
                            "invoice_number": fields["invoice_number"],
                            "invoice_date": fields["invoice_date"],
                            "vendor_name": fields["vendor_name"],
                            "category": fields["category"],
                            "amount": fields["amount"],
                            "currency": fields["currency"],
                            "ocr_status": ocr_res["status"],
                            "ocr_confidence": float(ocr_res["confidence"]),
                            "ocr_raw_text": ocr_res["raw_text"],
                            "ocr_engine": ocr_res["engine"],
                            "ocr_warnings": ocr_res["warnings"],
                            "ocr_missing_fields": ocr_res["missing_fields"],
                            "ocr_extracted_fields": ocr_res["ocr_extracted_fields"],
                            "field_evidence": ocr_res["field_evidence"],
                            "is_valid_document": True,
                            "document_category": doc_val["category"],
                            "document_type_name": doc_val["document_type_name"],
                            "document_validation": doc_val,
                        }

                        st.session_state["current_page"] = "Extracted Details"
                        st.rerun()
