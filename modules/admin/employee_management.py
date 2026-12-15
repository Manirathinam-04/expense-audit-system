"""
Employee Management Module (Administrative Control)
Allows administrators to add, view, edit, adjust budgets, and toggle activation status for employees.
"""

from html import escape
import pandas as pd
import streamlit as st

try:
    from config import DEPARTMENTS, CURRENCY_SYMBOL
    from database.models import (
        get_all_employees,
        get_employee_by_id,
        update_employee_details,
        update_employee_budget,
        toggle_employee_status,
    )
    from database.db_connection import log_activity
    from authentication.auth_service import register_employee
    from authentication.authorization import AuthorizationError, require_admin
    from modules.common.ui import escape_markdown
except ImportError:
    from expense_audit_system.config import DEPARTMENTS, CURRENCY_SYMBOL
    from expense_audit_system.database.models import (
        get_all_employees,
        get_employee_by_id,
        update_employee_details,
        update_employee_budget,
        toggle_employee_status,
    )
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.authentication.auth_service import register_employee
    from expense_audit_system.authentication.authorization import AuthorizationError, require_admin
    from expense_audit_system.modules.ui import escape_markdown


def render_employee_management(admin_user: dict) -> None:
    """Render the employee governance and management interface for Administrators."""
    # Backend authorization guard (does not rely on the sidebar router alone)
    try:
        if not admin_user or admin_user.get("role") != "admin":
            raise AuthorizationError("Administrator privileges are required for this page.")
        require_admin(admin_user.get("id"))
    except AuthorizationError as exc:
        st.error(f"Access denied: {exc}")
        return

    st.markdown(
        """
        <div class="page-header">
            <h1 class="page-title">Employee Governance & Management</h1>
            <p class="page-subtitle">Onboard workforce members, manage organizational departments, control reimbursement budgets, and enforce account statuses.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab_dir, tab_add, tab_edit = st.tabs([
        "👥 Employee Directory",
        "➕ Onboard New Employee",
        "⚙️ Edit Details & Manage Budgets",
    ])

    # -------------------------------------------------------------
    # TAB 1: EMPLOYEE DIRECTORY
    # -------------------------------------------------------------
    with tab_dir:
        st.markdown("### Organizational Workforce Directory")

        c1, c2, c3 = st.columns([1.5, 1.5, 2])
        with c1:
            dep_filter = st.selectbox(
                "Filter by Department",
                ["All"] + DEPARTMENTS,
                key="empmgmt_dep_filter",
            )
        with c2:
            status_filter = st.selectbox(
                "Filter by Status",
                ["All", "Active", "Inactive"],
                key="empmgmt_status_filter",
            )
        with c3:
            search_query = st.text_input(
                "Search by Name, Code, or Email",
                placeholder="Search...",
                key="empmgmt_search",
            )

        employees = get_all_employees(
            department=dep_filter,
            status=status_filter,
            search_query=search_query,
        )

        if not employees:
            st.info("No employees found matching the filter criteria.")
        else:
            table_rows = []
            for emp in employees:
                budget = float(emp["monthly_budget"])
                balance = float(emp["current_balance"])
                table_rows.append({
                    "Code": emp["employee_code"],
                    "Name": emp["full_name"],
                    "Department": emp["department"],
                    "Designation": emp["designation"],
                    "Monthly Budget": f"{CURRENCY_SYMBOL}{budget:,.2f}",
                    "Available Balance": f"{CURRENCY_SYMBOL}{balance:,.2f}",
                    "Claims Count": emp["total_claims"],
                    "Total Reimbursed": f"{CURRENCY_SYMBOL}{float(emp['total_reimbursed']):,.2f}",
                    "Status": emp["status"],
                })

            df_emp = pd.DataFrame(table_rows)
            st.dataframe(df_emp, width="stretch", hide_index=True)

            # Quick Statistics Overview
            total_budget_allocated = sum(float(e["monthly_budget"]) for e in employees)
            total_active = sum(1 for e in employees if e["status"] == "Active")
            st.caption(
                f"Showing {len(employees)} employees &bull; {total_active} Active &bull; Total Allocated Budget: {CURRENCY_SYMBOL}{total_budget_allocated:,.2f}"
            )

    # -------------------------------------------------------------
    # TAB 2: ONBOARD NEW EMPLOYEE
    # -------------------------------------------------------------
    with tab_add:
        st.markdown("### Onboard New Employee")
        st.caption("Create credentials and provision an organizational reimbursement account.")

        with st.form("admin_add_employee_form", clear_on_submit=False):
            col_a, col_b = st.columns(2)

            with col_a:
                st.markdown("##### 🔐 System Credentials")
                new_username = st.text_input("Username *", placeholder="e.g. sarah.connor")
                new_email = st.text_input("Corporate Email *", placeholder="sarah.connor@company.com")
                new_password = st.text_input("Initial Password *", type="password", placeholder="Min 8 chars: upper, lower, digit, symbol")

            with col_b:
                st.markdown("##### 👤 Employee Profile")
                new_fullname = st.text_input("Full Legal Name *", placeholder="Sarah Connor")
                new_dept = st.selectbox("Department *", DEPARTMENTS, key="add_dept_select")
                new_desig = st.text_input("Designation / Title *", placeholder="e.g. Lead QA Engineer")
                new_phone = st.text_input("Contact Phone", placeholder="+1 (555) 432-8765")

            st.markdown("##### 💰 Reimbursement Policy")
            new_budget = st.number_input(
                "Monthly Reimbursement Budget (₹) *",
                min_value=100.0,
                max_value=100000.0,
                value=2500.0,
                step=250.0,
                help="Maximum expense reimbursement allotment per month.",
            )

            submit_onboard = st.form_submit_button(
                "Provision Employee Account →",
                width="stretch",
                type="primary",
            )

            if submit_onboard:
                if not new_username or not new_email or not new_password or not new_fullname or not new_desig:
                    st.error("Please fill in all mandatory fields marked with an asterisk (*).")
                else:
                    success, msg, payload = register_employee(
                        username=new_username,
                        email=new_email,
                        password=new_password,
                        full_name=new_fullname,
                        department=new_dept,
                        designation=new_desig,
                        phone=new_phone,
                        monthly_budget=new_budget,
                        created_by_admin_id=admin_user["id"],
                    )

                    if success and payload:
                        st.success(
                            f"🎉 Employee account provisioned successfully!\n\n"
                            f"• **Employee Code:** `{payload['employee_code']}`\n"
                            f"• **Full Name:** {escape_markdown(payload['full_name'])}\n"
                            f"• **Department:** {escape_markdown(payload['department'])}\n"
                            f"• **Monthly Budget:** {CURRENCY_SYMBOL}{payload['monthly_budget']:,.2f}"
                        )
                    else:
                        st.error(msg)

    # -------------------------------------------------------------
    # TAB 3: EDIT DETAILS & MANAGE BUDGETS
    # -------------------------------------------------------------
    with tab_edit:
        st.markdown("### Edit Employee Details, Budgets & Access")
        all_emp_list = get_all_employees()

        if not all_emp_list:
            st.info("No registered employees available for editing.")
            return

        selected_code = st.selectbox(
            "Select Employee to Manage:",
            options=[e["employee_code"] for e in all_emp_list],
            format_func=lambda code: f"{code} - {[e['full_name'] for e in all_emp_list if e['employee_code'] == code][0]} ({[e['department'] for e in all_emp_list if e['employee_code'] == code][0]})",
            key="select_emp_for_edit",
        )

        emp_data = next((e for e in all_emp_list if e["employee_code"] == selected_code), None)

        if emp_data:
            emp_id = emp_data["id"]

            st.markdown(
                f"""
                <div class="employee-edit-banner">
                    <div style="font-weight: 700; font-size: 1.1rem; color: #0F172A;">
                        Managing: {escape(str(emp_data['full_name']))} ({escape(str(emp_data['employee_code']))})
                    </div>
                    <div style="font-size: 0.85rem; color: #475569; margin-top: 4px;">
                        Username: <code>{escape(str(emp_data['username']))}</code> &bull; Email: <code>{escape(str(emp_data['email']))}</code> &bull; Current Status: <strong>{escape(str(emp_data['status']))}</strong>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            # Sub-sections
            sec1, sec2 = st.columns(2)

            with sec1:
                st.markdown("#### 📝 Edit Profile Information")
                with st.form("edit_details_form"):
                    edit_fullname = st.text_input("Full Name", value=emp_data["full_name"])
                    current_dept_idx = DEPARTMENTS.index(emp_data["department"]) if emp_data["department"] in DEPARTMENTS else 0
                    edit_dept = st.selectbox("Department", DEPARTMENTS, index=current_dept_idx)
                    edit_desig = st.text_input("Designation", value=emp_data["designation"])
                    edit_phone = st.text_input("Phone Number", value=emp_data["phone"] or "")

                    save_details_btn = st.form_submit_button("Save Profile Changes", type="primary")

                    if save_details_btn:
                        update_employee_details(
                            employee_id=emp_id,
                            full_name=edit_fullname,
                            department=edit_dept,
                            designation=edit_desig,
                            phone=edit_phone,
                            actor_user_id=admin_user["id"],
                        )
                        log_activity(
                            admin_user["id"],
                            "EMPLOYEE_UPDATED",
                            f"Admin updated profile details for {emp_data['employee_code']} ({edit_fullname})",
                        )
                        st.success("✅ Profile details updated successfully.")
                        st.rerun()

            with sec2:
                st.markdown("#### 💳 Budget & Policy Controls")
                with st.form("edit_budget_form"):
                    curr_budget = float(emp_data["monthly_budget"])
                    curr_balance = float(emp_data["current_balance"])

                    edit_budget = st.number_input(
                        "Monthly Budget Limit (₹)",
                        min_value=0.0,
                        max_value=100000.0,
                        value=curr_budget,
                        step=250.0,
                    )
                    edit_balance = st.number_input(
                        "Current Available Balance (₹)",
                        min_value=0.0,
                        max_value=100000.0,
                        value=curr_balance,
                        step=250.0,
                        help="Remaining spend allowance for current billing period.",
                    )

                    save_budget_btn = st.form_submit_button("Update Budget & Balance", type="primary")

                    if save_budget_btn:
                        update_employee_budget(
                            employee_id=emp_id,
                            monthly_budget=float(edit_budget),
                            current_balance=float(edit_balance),
                            actor_user_id=admin_user["id"],
                        )
                        log_activity(
                            admin_user["id"],
                            "BUDGET_UPDATED",
                            f"Admin adjusted budget for {emp_data['employee_code']}: Budget=₹{edit_budget:,.2f}, Balance=₹{edit_balance:,.2f}",
                        )
                        st.success("✅ Budget limits updated successfully.")
                        st.rerun()

            # Status Activation / Deactivation Section
            st.markdown("---")
            st.markdown("#### 🔒 Account Status & Access Control")
            status_col1, status_col2 = st.columns([2, 1])

            with status_col1:
                if emp_data["status"] == "Active":
                    st.write(
                        "**Account Status: Active**\n"
                        "This employee has full permission to log in, submit claims, and view reimbursement status."
                    )
                else:
                    st.write(
                        "**Account Status: Inactive**\n"
                        "This employee is currently locked out from logging in and cannot submit new claims."
                    )

            with status_col2:
                if emp_data["status"] == "Active":
                    if st.button("🔴 Deactivate Account", type="secondary", width="stretch"):
                        toggle_employee_status(emp_id, "Inactive", actor_user_id=admin_user["id"])
                        log_activity(
                            admin_user["id"],
                            "EMPLOYEE_DEACTIVATED",
                            f"Admin deactivated employee {emp_data['employee_code']} ({emp_data['full_name']})",
                        )
                        st.warning(f"Employee {emp_data['employee_code']} has been deactivated.")
                        st.rerun()
                else:
                    if st.button("🟢 Activate Account", type="primary", width="stretch"):
                        toggle_employee_status(emp_id, "Active", actor_user_id=admin_user["id"])
                        log_activity(
                            admin_user["id"],
                            "EMPLOYEE_ACTIVATED",
                            f"Admin activated employee {emp_data['employee_code']} ({emp_data['full_name']})",
                        )
                        st.success(f"Employee {emp_data['employee_code']} has been activated.")
                        st.rerun()

