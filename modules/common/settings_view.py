"""
Settings Page
Reference Screen 5: Professional settings page with profile & account information and application settings.
"""

from pathlib import Path
import streamlit as st

try:
    from config import (
        APP_NAME,
        APP_VERSION,
        DB_PATH,
        UPLOADS_DIR,
        MAX_FILE_SIZE_MB,
        ALLOWED_EXTENSIONS,
        CURRENCY_CODE,
        CURRENCY_SYMBOL,
    )
    from database.models import (
        get_user_by_id,
        get_employee_by_user_id,
        update_employee_details,
    )
    from authentication.auth_service import hash_password, verify_password, validate_password_strength
    from database.db_connection import execute_commit, log_activity
except ImportError:
    from expense_audit_system.config import (
        APP_NAME,
        APP_VERSION,
        DB_PATH,
        UPLOADS_DIR,
        MAX_FILE_SIZE_MB,
        ALLOWED_EXTENSIONS,
        CURRENCY_CODE,
        CURRENCY_SYMBOL,
    )
    from expense_audit_system.database.models import (
        get_user_by_id,
        get_employee_by_user_id,
        update_employee_details,
    )
    from expense_audit_system.authentication.auth_service import hash_password, verify_password, validate_password_strength
    from expense_audit_system.database.db_connection import execute_commit, log_activity


def render_settings_page(user: dict) -> None:
    """Render Reference Screen 5: Settings."""
    st.markdown(
        """
        <div class="page-title-section">
            <h1 class="main-page-title">Settings</h1>
            <p class="main-page-subtitle">Manage user account profile credentials, organization preferences, and corporate expense audit configurations.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab_profile, tab_app, tab_audit_policy = st.tabs([
        "👤 Profile & Account",
        "⚙️ Application Settings",
        "📋 Expense Audit Policy",
    ])

    # -------------------------------------------------------------
    # TAB 1: PROFILE & ACCOUNT INFORMATION
    # -------------------------------------------------------------
    with tab_profile:
        col_info, col_pwd = st.columns([1.2, 1])

        with col_info:
            with st.container(border=True, key="card_account"):
                st.markdown('<h3 class="card-title">User Account Information</h3>', unsafe_allow_html=True)

                user_db = get_user_by_id(user["id"])
                emp_info = get_employee_by_user_id(user["id"]) if user.get("role") == "employee" else None

                st.text_input("Username", value=user["username"], disabled=True)
                st.text_input("Corporate Email", value=user["email"], disabled=True)
                st.text_input("Role & Permissions", value="Administrator (Full Access)" if user.get("role") == "admin" else "Employee (Standard Access)", disabled=True)

                if emp_info:
                    st.text_input("Employee Code", value=emp_info["employee_code"], disabled=True)
                    st.text_input("Department", value=emp_info["department"], disabled=True)
                    st.text_input("Designation", value=emp_info["designation"], disabled=True)
                    st.caption(
                        f"Current Reimbursement Allowance: **{CURRENCY_SYMBOL}{float(emp_info['current_balance']):,.2f}** "
                        f"of {CURRENCY_SYMBOL}{float(emp_info['monthly_budget']):,.2f}"
                    )

        with col_pwd:
            with st.container(border=True, key="card_password"):
                st.markdown('<h3 class="card-title">Security & Password</h3>', unsafe_allow_html=True)

                with st.form("change_password_form"):
                    curr_pwd = st.text_input("Current Password *", type="password")
                    new_pwd = st.text_input("New Password *", type="password")
                    confirm_pwd = st.text_input("Confirm New Password *", type="password")

                    save_pwd_btn = st.form_submit_button("Update Password", type="primary")

                    if save_pwd_btn:
                        if not curr_pwd or not new_pwd:
                            st.error("⚠️ Please fill in all password fields.")
                        elif new_pwd != confirm_pwd:
                            st.error("⚠️ New passwords do not match.")
                        elif validate_password_strength(new_pwd):
                            st.error(f"⚠️ {validate_password_strength(new_pwd)}")
                        else:
                            if not verify_password(curr_pwd, user_db["password_hash"]):
                                st.error("⚠️ Current password is incorrect.")
                            else:
                                new_hashed = hash_password(new_pwd)
                                execute_commit(
                                    "UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                    (new_hashed, user["id"]),
                                )
                                log_activity(user["id"], "PASSWORD_CHANGED", "User successfully changed account password.")
                                st.success("✅ Password updated successfully!")

    # -------------------------------------------------------------
    # TAB 2: APPLICATION SETTINGS
    # -------------------------------------------------------------
    with tab_app:
        st.markdown(
            f"""
            <div class="content-card">
                <h3 class="card-title">Application Environment</h3>
                <table class="audit-summary-table">
                    <tr><td>Application Name:</td><td><strong>{APP_NAME}</strong></td></tr>
                    <tr><td>Version:</td><td><code>{APP_VERSION}</code></td></tr>
                    <tr><td>Database Backend:</td><td><code>SQLite 3 ({DB_PATH.name})</code></td></tr>
                    <tr><td>Storage Repository:</td><td><code>{UPLOADS_DIR.resolve()}</code></td></tr>
                    <tr><td>Allowed Invoices:</td><td><code>{', '.join(sorted(ALLOWED_EXTENSIONS)).upper()}</code></td></tr>
                    <tr><td>Max File Size:</td><td><code>{MAX_FILE_SIZE_MB} MB</code></td></tr>
                    <tr><td>Currency Code:</td><td><code>{CURRENCY_CODE} ({CURRENCY_SYMBOL})</code></td></tr>
                </table>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown("<div style='margin-top: 18px;'></div>", unsafe_allow_html=True)

        st.markdown(
            """
            <div class="content-card">
                <h3 class="card-title">AI & Vision OCR Engine Status</h3>
                <div style="display: flex; gap: 14px; flex-wrap: wrap;">
                    <div style="flex: 1; min-width: 260px; background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; padding: 14px;">
                        <div style="font-weight: 700; color: #0F172A; margin-bottom: 4px;">📑 Vision OCR Pipeline</div>
                        <span class="file-tag">Phase 2 Architecture Target</span>
                        <div style="font-size: 0.82rem; color: #64748B; margin-top: 8px;">
                            Phase 1 foundation implements file validation, header magic checks, secure token storage, and manual correction interface.
                        </div>
                    </div>
                    <div style="flex: 1; min-width: 260px; background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; padding: 14px;">
                        <div style="font-weight: 700; color: #0F172A; margin-bottom: 4px;">🤖 Multi-Agent Technology</div>
                        <span class="file-tag">Phase 2 Architecture Target</span>
                        <div style="font-size: 0.82rem; color: #64748B; margin-top: 8px;">
                            Phase 1 foundation implements deterministic rule verification (Duplicate, Expiry, Format, Budget checks).
                        </div>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # -------------------------------------------------------------
    # TAB 3: EXPENSE AUDIT POLICY
    # -------------------------------------------------------------
    with tab_audit_policy:
        st.markdown(
            """
            <div class="content-card">
                <h3 class="card-title">Corporate Reimbursement Policy Rules</h3>
                <p style="font-size: 0.88rem; color: #64748B; margin-bottom: 16px;">
                    Active automated rules enforced by the audit verification engine:
                </p>
                <div style="display: flex; flex-direction: column; gap: 10px;">
                    <div class="policy-rule-row">
                        <span style="font-weight: 600; color: #0F172A;">1. Invoice Format & Legitimate Merchant:</span>
                        <span style="color: #475569;">Mandatory vendor name, date, invoice number, and genuine document receipt.</span>
                    </div>
                    <div class="policy-rule-row">
                        <span style="font-weight: 600; color: #0F172A;">2. Duplicate Detection:</span>
                        <span style="color: #475569;">Rejects claims matching prior disbursements with identical merchant, date, and amount.</span>
                    </div>
                    <div class="policy-rule-row">
                        <span style="font-weight: 600; color: #0F172A;">3. 60-Day Filing Expiry:</span>
                        <span style="color: #475569;">Receipts older than 60 days from transaction date trigger warning for managerial exception.</span>
                    </div>
                    <div class="policy-rule-row">
                        <span style="font-weight: 600; color: #0F172A;">4. Departmental Budget Ceiling:</span>
                        <span style="color: #475569;">Claim must not exceed claimant's available balance without administrative approval.</span>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

