"""
Employee Dashboard Module
Provides employee metrics, budget visualization, claim submission form, and expense history.
"""

from datetime import date
from html import escape
import pandas as pd
import streamlit as st

try:
    from config import EXPENSE_CATEGORIES, CURRENCY_SYMBOL, CURRENCY_CODE
    from database.models import (
        get_employee_by_user_id,
        get_employee_stats,
        get_claims_by_employee,
        submit_expense_claim,
    )
    from database.db_connection import log_activity
    from modules.common.invoice_upload import (
        validate_invoice_file,
        save_invoice_file,
        render_invoice_preview,
    )
except ImportError:
    from expense_audit_system.config import EXPENSE_CATEGORIES, CURRENCY_SYMBOL, CURRENCY_CODE
    from expense_audit_system.database.models import (
        get_employee_by_user_id,
        get_employee_stats,
        get_claims_by_employee,
        submit_expense_claim,
    )
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.modules.invoice_upload import (
        validate_invoice_file,
        save_invoice_file,
        render_invoice_preview,
    )


def render_employee_dashboard(user: dict) -> None:
    """Main rendering entry point for Employee Portal."""
    employee = get_employee_by_user_id(user["id"])

    if not employee:
        st.error("No employee profile found for this user account. Please contact an administrator.")
        return

    # Check active status
    if employee["status"] != "Active":
        st.warning("⚠️ Your employee profile has been deactivated. Please contact your administrator.")
        return

    emp_id = employee["id"]
    stats = get_employee_stats(emp_id)

    # 1. Welcome & Employee Information Section
    monthly_budget = float(employee["monthly_budget"])
    current_balance = float(employee["current_balance"])
    spent_amount = max(0.0, monthly_budget - current_balance)
    budget_usage_pct = min(100.0, (spent_amount / monthly_budget * 100.0)) if monthly_budget > 0 else 0.0

    st.markdown(
        f"""
        <div class="welcome-banner">
            <div style="display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 16px;">
                <div>
                    <div class="welcome-badge">👤 Employee Self-Service Portal</div>
                    <h1 class="welcome-heading">Welcome back, {escape(str(employee['full_name']))}</h1>
                    <p class="welcome-subtext">
                        ID: <strong>{escape(str(employee['employee_code']))}</strong> &bull; 
                        Department: <strong>{escape(str(employee['department']))}</strong> &bull; 
                        Role: <strong>{escape(str(employee['designation']))}</strong>
                    </p>
                </div>
                <div class="budget-capsule">
                    <div style="font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.05em; color: #64748B;">
                        Remaining Budget
                    </div>
                    <div style="font-size: 1.6rem; font-weight: 700; color: #0F172A;">
                        {CURRENCY_SYMBOL}{current_balance:,.2f}
                    </div>
                    <div style="font-size: 0.75rem; color: #64748B;">
                        of {CURRENCY_SYMBOL}{monthly_budget:,.2f} monthly limit ({budget_usage_pct:.0f}% utilized)
                    </div>
                </div>
            </div>
            <div class="budget-progress-container">
                <div class="budget-progress-bar" style="width: {budget_usage_pct:.1f}%;"></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 2. Key Metrics Cards
    col1, col2, col3, col4, col5 = st.columns(5)

    with col1:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Total Claims</div>
                <div class="metric-value">{stats['total_claims']}</div>
                <div class="metric-subtext">Lifetime submitted</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with col2:
        st.markdown(
            f"""
            <div class="metric-card metric-card-pending">
                <div class="metric-label">Pending Audit</div>
                <div class="metric-value">{stats['pending_claims']}</div>
                <div class="metric-subtext">{CURRENCY_SYMBOL}{stats['pending_amount']:,.2f} in review</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with col3:
        st.markdown(
            f"""
            <div class="metric-card metric-card-approved">
                <div class="metric-label">Approved</div>
                <div class="metric-value">{stats['approved_claims']}</div>
                <div class="metric-subtext">{CURRENCY_SYMBOL}{stats['approved_amount']:,.2f} reimbursed</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with col4:
        st.markdown(
            f"""
            <div class="metric-card metric-card-rejected">
                <div class="metric-label">Rejected</div>
                <div class="metric-value">{stats['rejected_claims']}</div>
                <div class="metric-subtext">Claims declined</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with col5:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Total Amount</div>
                <div class="metric-value">{CURRENCY_SYMBOL}{stats['total_amount']:,.2f}</div>
                <div class="metric-subtext">All submitted claims</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown("<div style='margin-top: 24px;'></div>", unsafe_allow_html=True)

    # 3. Main Employee Tabs
    tab_history, tab_submit = st.tabs(["📋 Expense History & Claims", "➕ Submit New Expense Claim"])

    # -------------------------------------------------------------
    # TAB 1: EXPENSE HISTORY
    # -------------------------------------------------------------
    with tab_history:
        st.markdown("### Expense Reimbursement History")
        st.caption("View the real-time review status, audit trail, and details for all your submitted claims.")

        # Filter controls
        f_col1, f_col2, _ = st.columns([1.5, 1.5, 3])
        with f_col1:
            status_filter = st.selectbox(
                "Filter by Status",
                ["All", "Pending", "Approved", "Rejected"],
                key="emp_filter_status",
            )
        with f_col2:
            category_filter = st.selectbox(
                "Filter by Category",
                ["All"] + EXPENSE_CATEGORIES,
                key="emp_filter_category",
            )

        claims = get_claims_by_employee(
            employee_id=emp_id,
            status=status_filter,
            category=category_filter,
        )

        if not claims:
            st.info("ℹ️ No expense claims found matching the selected filter criteria. Click 'Submit New Expense Claim' to get started.")
        else:
            # Summary Table
            table_data = []
            for c in claims:
                table_data.append({
                    "Ref #": c["claim_reference"],
                    "Date": c["expense_date"],
                    "Category": c["category"],
                    "Merchant": c["merchant_name"],
                    "Amount": f"{CURRENCY_SYMBOL}{c['amount']:,.2f}",
                    "Status": c["status"],
                    "Submitted At": c["submitted_at"][:16] if c["submitted_at"] else "N/A",
                })

            df_claims = pd.DataFrame(table_data)
            st.dataframe(df_claims, width="stretch", hide_index=True)

            st.markdown("#### Claim Details & Receipt Inspection")
            selected_ref = st.selectbox(
                "Select a claim to inspect details and invoice receipt:",
                options=[c["claim_reference"] for c in claims],
                format_func=lambda ref: f"{ref} - {[c['merchant_name'] for c in claims if c['claim_reference'] == ref][0]} ({CURRENCY_SYMBOL}{[c['amount'] for c in claims if c['claim_reference'] == ref][0]:,.2f})",
                key="emp_select_claim",
            )

            selected_claim = next((c for c in claims if c["claim_reference"] == selected_ref), None)

            if selected_claim:
                with st.container():
                    d_col1, d_col2 = st.columns([1.2, 1])

                    with d_col1:
                        badge_class = f"badge-{selected_claim['status'].lower()}"
                        st.markdown(
                            f"""
                            <div class="claim-details-box">
                                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                                    <h3 style="margin: 0; color: #0F172A;">{selected_claim['claim_reference']}</h3>
                                    <span class="status-badge {badge_class}">{selected_claim['status']}</span>
                                </div>
                                <table style="width: 100%; border-collapse: collapse; font-size: 0.9rem;">
                                    <tr><td style="padding: 6px 0; color: #64748B;">Merchant:</td><td style="font-weight: 600;">{selected_claim['merchant_name']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Amount:</td><td style="font-weight: 600; color: #0F172A;">{CURRENCY_SYMBOL}{selected_claim['amount']:,.2f} {selected_claim['currency']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Expense Date:</td><td style="font-weight: 600;">{selected_claim['expense_date']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Category:</td><td style="font-weight: 600;">{selected_claim['category']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Submitted On:</td><td>{selected_claim['submitted_at']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Business Purpose:</td><td style="font-style: italic;">{selected_claim['description'] or 'None provided'}</td></tr>
                                </table>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )

                        if selected_claim["admin_remarks"]:
                            st.markdown(
                                f"""
                                <div class="admin-remarks-box">
                                    <div style="font-weight: 600; font-size: 0.85rem; color: #0F172A; margin-bottom: 4px;">
                                        💬 Auditor / Admin Feedback:
                                    </div>
                                    <p style="margin: 0; color: #334155; font-size: 0.9rem;">
                                        "{selected_claim['admin_remarks']}"
                                    </p>
                                    <div style="font-size: 0.75rem; color: #64748B; margin-top: 4px;">
                                        Reviewed at: {selected_claim.get('reviewed_at') or 'N/A'} by {selected_claim.get('reviewer_username') or 'Admin'}
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )

                    with d_col2:
                        st.markdown("##### Attached Receipt / Invoice")
                        render_invoice_preview(
                            stored_filename=selected_claim["invoice_path"],
                            original_name=selected_claim["invoice_filename"],
                            mime_type=selected_claim["invoice_mime_type"],
                        )

    # -------------------------------------------------------------
    # TAB 2: SUBMIT NEW CLAIM
    # -------------------------------------------------------------
    with tab_submit:
        st.markdown("### Submit a New Expense Reimbursement Claim")
        st.caption("Provide complete details and attach the corresponding receipt or tax invoice.")

        with st.form("new_claim_form", clear_on_submit=False):
            sc1, sc2 = st.columns(2)

            with sc1:
                claim_category = st.selectbox(
                    "Expense Category *",
                    EXPENSE_CATEGORIES,
                    help="Select the category that best matches your expense item.",
                )
                claim_merchant = st.text_input(
                    "Merchant / Vendor Name *",
                    placeholder="e.g. Delta Airlines, AWS, Office Depot",
                    help="Name of the business where payment was made.",
                )
                claim_amount = st.number_input(
                    f"Claim Amount ({CURRENCY_SYMBOL}) *",
                    min_value=0.50,
                    max_value=50000.0,
                    value=50.0,
                    step=5.0,
                    help="Total invoiced expenditure to be reimbursed.",
                )

            with sc2:
                claim_date = st.date_input(
                    "Expense Incurred Date *",
                    value=date.today(),
                    max_value=date.today(),
                    help="The transaction date printed on the invoice receipt.",
                )
                claim_description = st.text_area(
                    "Business Purpose / Description",
                    placeholder="e.g. Purchased annual team development licenses for frontend developers.",
                    help="Provide brief context for administrative auditing.",
                    height=108,
                )

            st.markdown("#### Invoice / Receipt Attachment")
            st.caption("Upload a JPG, PNG, or PDF file of your receipt (Maximum 10MB).")
            uploaded_file = st.file_uploader(
                "Choose Invoice Document",
                type=["jpg", "jpeg", "png", "pdf"],
                help="Only genuine JPG, PNG, and PDF receipt documents are accepted.",
            )

            # Warning if claim exceeds current remaining balance
            if claim_amount > current_balance:
                st.warning(
                    f"⚠️ Note: Claim amount ({CURRENCY_SYMBOL}{claim_amount:,.2f}) exceeds your current remaining monthly balance ({CURRENCY_SYMBOL}{current_balance:,.2f}). "
                    "You may still submit, but approval may require managerial budget exception."
                )

            submit_claim_btn = st.form_submit_button(
                "Submit Expense Claim for Audit →",
                width="stretch",
                type="primary",
            )

            if submit_claim_btn:
                # Validation
                if not claim_merchant or not claim_merchant.strip():
                    st.error("Please enter the Merchant / Vendor name.")
                elif claim_amount <= 0:
                    st.error("Claim amount must be strictly greater than 0.")
                elif uploaded_file is None:
                    st.error("Please attach a valid invoice receipt file before submitting.")
                else:
                    is_valid, err_msg, file_meta = validate_invoice_file(uploaded_file)
                    if not is_valid:
                        st.error(f"Invoice Validation Error: {err_msg}")
                    else:
                        temp_claim_ref = f"CLM-{date.today().strftime('%Y%m')}"
                        saved_ok, save_err, stored_name = save_invoice_file(uploaded_file, temp_claim_ref)
                        if not saved_ok:
                            st.error(f"Storage Error: {save_err}")
                        else:
                            try:
                                claim_result = submit_expense_claim(
                                    actor_user_id=user["id"],
                                    requested_employee_id=emp_id,
                                    category=claim_category,
                                    amount=float(claim_amount),
                                    expense_date=claim_date,
                                    merchant_name=claim_merchant.strip(),
                                    description=claim_description.strip() if claim_description else "",
                                    invoice_path=stored_name,
                                    invoice_filename=file_meta["original_filename"],
                                    invoice_file_size=file_meta["size_bytes"],
                                    invoice_mime_type=file_meta["mime_type"],
                                    currency=CURRENCY_CODE,
                                )

                                log_activity(
                                    user["id"],
                                    "CLAIM_SUBMITTED",
                                    f"Employee {employee['full_name']} ({employee['employee_code']}) submitted claim {claim_result['claim_reference']} for {CURRENCY_SYMBOL}{claim_amount:.2f}",
                                )

                                st.success(
                                    f"✅ Claim **{claim_result['claim_reference']}** submitted successfully for {CURRENCY_SYMBOL}{claim_amount:,.2f}!\n\n"
                                    f"Receipt '{file_meta['original_filename']}' ({file_meta['size_formatted']}) securely uploaded and queued for audit review."
                                )
                                st.rerun()

                            except Exception as ex:
                                st.error(f"Failed to submit claim: {str(ex)}")

