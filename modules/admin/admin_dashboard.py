"""
Admin Dashboard Module
Executive command center for expense audits, claim approval workflows, analytics, and activity trails.
"""

from html import escape
import pandas as pd
import streamlit as st

try:
    from config import CURRENCY_SYMBOL, EXPENSE_CATEGORIES, DEPARTMENTS
    from database.models import (
        get_system_stats,
        get_all_claims,
        get_claim_by_id,
        update_claim_status,
        get_recent_activities,
    )
    from database.db_connection import log_activity
    from modules.common.invoice_upload import render_invoice_preview
    from modules.admin.employee_management import render_employee_management
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL, EXPENSE_CATEGORIES, DEPARTMENTS
    from expense_audit_system.database.models import (
        get_system_stats,
        get_all_claims,
        get_claim_by_id,
        update_claim_status,
        get_recent_activities,
    )
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.modules.invoice_upload import render_invoice_preview
    from expense_audit_system.modules.employee_management import render_employee_management


def render_admin_dashboard(admin_user: dict) -> None:
    """Render the master administrative auditing console."""
    stats = get_system_stats()

    # 1. Executive Banner
    st.markdown(
        f"""
        <div class="admin-header-banner">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;">
                <div>
                    <div class="admin-badge">🛡️ Administrator Audit Console</div>
                    <h1 class="admin-title">Executive Expense Governance Dashboard</h1>
                    <p class="admin-subtitle">Real-time enterprise oversight, claim approvals, workforce budgets, and compliance auditing.</p>
                </div>
                <div class="admin-user-info">
                    Signed in as: <strong>{escape(str(admin_user['username']))}</strong> ({escape(str(admin_user['email']))})
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 2. Executive KPI Metrics Cards
    kpi1, kpi2, kpi3, kpi4, kpi5 = st.columns(5)

    with kpi1:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Total Employees</div>
                <div class="metric-value">{stats['total_employees']}</div>
                <div class="metric-subtext">{stats.get('active_employees', 0)} Active accounts</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with kpi2:
        st.markdown(
            f"""
            <div class="metric-card">
                <div class="metric-label">Total Claims</div>
                <div class="metric-value">{stats['total_claims']}</div>
                <div class="metric-subtext">{CURRENCY_SYMBOL}{stats['total_amount']:,.2f} total value</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with kpi3:
        st.markdown(
            f"""
            <div class="metric-card metric-card-pending">
                <div class="metric-label">Pending Claims</div>
                <div class="metric-value">{stats['pending_claims']}</div>
                <div class="metric-subtext">{CURRENCY_SYMBOL}{stats['pending_amount']:,.2f} awaiting review</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with kpi4:
        st.markdown(
            f"""
            <div class="metric-card metric-card-approved">
                <div class="metric-label">Approved Claims</div>
                <div class="metric-value">{stats['approved_claims']}</div>
                <div class="metric-subtext">{CURRENCY_SYMBOL}{stats['approved_amount']:,.2f} disbursed</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with kpi5:
        st.markdown(
            f"""
            <div class="metric-card metric-card-rejected">
                <div class="metric-label">Rejected Claims</div>
                <div class="metric-value">{stats['rejected_claims']}</div>
                <div class="metric-subtext">Declined policy claims</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown("<div style='margin-top: 24px;'></div>", unsafe_allow_html=True)

    # 3. Main Operational Tabs
    tab_claims, tab_mgmt, tab_activity = st.tabs([
        "⚖️ Claim Audit & Review Queue",
        "👥 Employee Management",
        "📜 System Audit Trail & Activities",
    ])

    # -------------------------------------------------------------
    # TAB 1: CLAIMS AUDIT & APPROVAL QUEUE
    # -------------------------------------------------------------
    with tab_claims:
        st.markdown("### Expense Claims Audit Queue")
        st.caption("Inspect submitted receipts, evaluate budget constraints, and execute approval or rejection actions.")

        f1, f2, f3, f4 = st.columns([1.5, 1.5, 1.5, 2])
        with f1:
            stat_filter = st.selectbox(
                "Filter by Status",
                ["All", "Pending", "Approved", "Rejected"],
                key="admin_claim_stat",
            )
        with f2:
            dept_filter = st.selectbox(
                "Filter by Department",
                ["All"] + DEPARTMENTS,
                key="admin_claim_dept",
            )
        with f3:
            cat_filter = st.selectbox(
                "Filter by Category",
                ["All"] + EXPENSE_CATEGORIES,
                key="admin_claim_cat",
            )
        with f4:
            search_text = st.text_input(
                "Search claims...",
                placeholder="Reference #, Merchant, Employee...",
                key="admin_claim_search",
            )

        all_claims = get_all_claims(
            status=stat_filter,
            category=cat_filter,
            department=dept_filter,
            search_query=search_text,
        )

        if not all_claims:
            st.info("No reimbursement claims found matching current filter parameters.")
        else:
            table_records = []
            for c in all_claims:
                table_records.append({
                    "Ref #": c["claim_reference"],
                    "Employee": f"{c['employee_name']} ({c['employee_code']})",
                    "Department": c["department"],
                    "Date": c["expense_date"],
                    "Category": c["category"],
                    "Merchant": c["merchant_name"],
                    "Amount": f"{CURRENCY_SYMBOL}{c['amount']:,.2f}",
                    "Status": c["status"],
                    "Submitted": c["submitted_at"][:16] if c["submitted_at"] else "N/A",
                })

            df_claims = pd.DataFrame(table_records)
            st.dataframe(df_claims, width="stretch", hide_index=True)

            st.markdown("---")
            st.markdown("### Detailed Claim Audit & Decision Terminal")

            selected_claim_ref = st.selectbox(
                "Select a claim to review and audit:",
                options=[c["claim_reference"] for c in all_claims],
                format_func=lambda ref: f"{ref} - {[c['employee_name'] for c in all_claims if c['claim_reference'] == ref][0]} | {[c['merchant_name'] for c in all_claims if c['claim_reference'] == ref][0]} ({CURRENCY_SYMBOL}{[c['amount'] for c in all_claims if c['claim_reference'] == ref][0]:,.2f}) [{[c['status'] for c in all_claims if c['claim_reference'] == ref][0]}]",
                key="admin_select_claim_box",
            )

            claim_data = next((c for c in all_claims if c["claim_reference"] == selected_claim_ref), None)

            if claim_data:
                full_claim = get_claim_by_id(claim_data["id"])
                if full_claim:
                    audit_col1, audit_col2 = st.columns([1.2, 1])

                    with audit_col1:
                        badge_style = f"badge-{full_claim['status'].lower()}"
                        emp_budget = float(full_claim.get("monthly_budget", 0))
                        emp_balance = float(full_claim.get("current_balance", 0))
                        claim_amount = float(full_claim["amount"])

                        st.markdown(
                            f"""
                            <div class="claim-details-box">
                                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                                    <h2 style="margin: 0; font-size: 1.4rem; color: #0F172A;">{full_claim['claim_reference']}</h2>
                                    <span class="status-badge {badge_style}">{full_claim['status']}</span>
                                </div>
                                <table style="width: 100%; border-collapse: collapse; font-size: 0.9rem;">
                                    <tr><td style="padding: 6px 0; color: #64748B;">Claimant:</td><td style="font-weight: 600;">{full_claim['employee_name']} ({full_claim['employee_code']})</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Department:</td><td>{full_claim['department']} &bull; {full_claim['designation']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Merchant / Vendor:</td><td style="font-weight: 600;">{full_claim['merchant_name']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Expense Date:</td><td style="font-weight: 600;">{full_claim['expense_date']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Category:</td><td>{full_claim['category']}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Claimed Amount:</td><td style="font-size: 1.2rem; font-weight: 700; color: #0F172A;">{CURRENCY_SYMBOL}{claim_amount:,.2f}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Remaining Balance:</td><td style="font-weight: 600; color: {'#059669' if emp_balance >= claim_amount else '#DC2626'};">{CURRENCY_SYMBOL}{emp_balance:,.2f} (Budget: {CURRENCY_SYMBOL}{emp_budget:,.2f})</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Description / Reason:</td><td style="font-style: italic;">{full_claim['description'] or 'No description entered'}</td></tr>
                                    <tr><td style="padding: 6px 0; color: #64748B;">Submitted At:</td><td>{full_claim['submitted_at']}</td></tr>
                                </table>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )

                        # Budget Warning Check
                        if claim_amount > emp_balance and full_claim["status"] == "Pending":
                            st.warning(
                                f"⚠️ Budget Alert: Claim amount ({CURRENCY_SYMBOL}{claim_amount:,.2f}) exceeds employee's remaining balance ({CURRENCY_SYMBOL}{emp_balance:,.2f})."
                            )

                        # Decision Action Box
                        st.markdown("#### ⚖️ Audit Decision & Feedback")
                        with st.form(f"decision_form_{full_claim['id']}"):
                            remarks = st.text_area(
                                "Administrative Feedback / Reason *",
                                value=full_claim.get("admin_remarks") or "",
                                placeholder="Enter approval rationale or justification for rejection...",
                                help="This note is permanently recorded on the claim and displayed to the employee.",
                            )

                            b_col1, b_col2, b_col3 = st.columns(3)
                            with b_col1:
                                approve_btn = st.form_submit_button(
                                    "✅ Approve Claim",
                                    type="primary",
                                    width="stretch",
                                )
                            with b_col2:
                                reject_btn = st.form_submit_button(
                                    "❌ Reject Claim",
                                    type="secondary",
                                    width="stretch",
                                )
                            with b_col3:
                                reset_btn = st.form_submit_button(
                                    "🔄 Mark as Pending",
                                    width="stretch",
                                )

                            if approve_btn:
                                if not remarks.strip():
                                    st.error("Please provide brief remarks before approving.")
                                else:
                                    update_claim_status(
                                        claim_id=full_claim["id"],
                                        new_status="Approved",
                                        admin_user_id=admin_user["id"],
                                        admin_remarks=remarks.strip(),
                                    )
                                    st.success(f"Claim {full_claim['claim_reference']} has been Approved!")
                                    st.rerun()

                            if reject_btn:
                                if not remarks.strip():
                                    st.error("Rejection requires a documented reason in the remarks field.")
                                else:
                                    update_claim_status(
                                        claim_id=full_claim["id"],
                                        new_status="Rejected",
                                        admin_user_id=admin_user["id"],
                                        admin_remarks=remarks.strip(),
                                    )
                                    st.warning(f"Claim {full_claim['claim_reference']} has been Rejected.")
                                    st.rerun()

                            if reset_btn:
                                update_claim_status(
                                    claim_id=full_claim["id"],
                                    new_status="Pending",
                                    admin_user_id=admin_user["id"],
                                    admin_remarks=remarks.strip(),
                                )
                                st.info(f"Claim {full_claim['claim_reference']} reverted to Pending status.")
                                st.rerun()

                    with audit_col2:
                        st.markdown("#### 📄 Invoiced Receipt / Document")
                        render_invoice_preview(
                            stored_filename=full_claim["invoice_path"],
                            original_name=full_claim["invoice_filename"],
                            mime_type=full_claim["invoice_mime_type"],
                        )

    # -------------------------------------------------------------
    # TAB 2: EMPLOYEE MANAGEMENT
    # -------------------------------------------------------------
    with tab_mgmt:
        render_employee_management(admin_user)

    # -------------------------------------------------------------
    # TAB 3: SYSTEM AUDIT TRAIL & ACTIVITIES
    # -------------------------------------------------------------
    with tab_activity:
        st.markdown("### System-Wide Audit Activity Trail")
        st.caption("Immutable chronological record of user authentication, claim transitions, budget modifications, and policy changes.")

        limit_count = st.slider("Number of recent activities to show", min_value=10, max_value=100, value=25, step=5)
        activities = get_recent_activities(limit=limit_count)

        if not activities:
            st.info("No system activities recorded yet.")
        else:
            log_records = []
            for act in activities:
                log_records.append({
                    "Timestamp": act["created_at"],
                    "Action": act["action"],
                    "Actor": act.get("username") or "System",
                    "Role": (act.get("role") or "System").capitalize(),
                    "Description": act["description"],
                })

            df_logs = pd.DataFrame(log_records)
            st.dataframe(df_logs, width="stretch", hide_index=True)

