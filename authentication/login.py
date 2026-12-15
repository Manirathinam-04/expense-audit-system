"""
Login & User Authentication UI Component
Modern Enterprise SaaS Login Card with Role-Based Access and Employee Registration.
"""

from pathlib import Path
from typing import Optional, Dict, Any
import streamlit as st

try:
    from config import (
        APP_NAME,
        APP_SUBTITLE,
        DEPARTMENTS,
    )
    from authentication.auth_service import authenticate_user, register_employee
    from authentication.authorization import validate_session_user
    from database.db_connection import execute_query
except ImportError:
    from expense_audit_system.config import (
        APP_NAME,
        APP_SUBTITLE,
        DEPARTMENTS,
    )
    from expense_audit_system.authentication.auth_service import (
        authenticate_user,
        register_employee,
    )
    from expense_audit_system.authentication.authorization import validate_session_user
    from expense_audit_system.database.db_connection import execute_query

try:
    from config import UPLOADS_DIR
except ImportError:
    from expense_audit_system.config import UPLOADS_DIR

# Key used to carry a one-time message (e.g. "account deactivated") across a session reset.
AUTH_NOTICE_KEY = "auth_notice"


def init_auth_session() -> None:
    """Initialize authentication session state variables."""
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if "user" not in st.session_state:
        st.session_state["user"] = None
    if "role" not in st.session_state:
        st.session_state["role"] = None
    if "employee" not in st.session_state:
        st.session_state["employee"] = None


def _discard_unsubmitted_upload() -> None:
    """Delete this session's temporary invoice file if it was never attached to a claim."""
    draft = st.session_state.get("active_audit") or {}
    stored = draft.get("stored_filename")
    if not stored or draft.get("claim_id"):
        return
    try:
        referenced = execute_query(
            "SELECT 1 FROM expense_claims WHERE invoice_path = ? LIMIT 1", (stored,)
        )
        target = UPLOADS_DIR / Path(stored).name
        if not referenced and target.is_file():
            target.unlink()
    except Exception:
        pass  # cleanup is best-effort; never block logout


def clear_session_state(notice: Optional[str] = None) -> None:
    """
    Remove EVERY session key (auth data, upload drafts, extracted details, selected
    employees, audit results, page/widget state) so nothing leaks to the next user.
    """
    _discard_unsubmitted_upload()
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if "user" in st.query_params:  # legacy remember-me parameter
        del st.query_params["user"]
    init_auth_session()
    if notice:
        st.session_state[AUTH_NOTICE_KEY] = notice


def login_user(payload: Dict[str, Any]) -> None:
    """Commit user authentication to Streamlit session state (starting from a clean session)."""
    clear_session_state()
    st.session_state["authenticated"] = True
    st.session_state["user"] = {
        "id": payload["user_id"],
        "username": payload["username"],
        "email": payload["email"],
        "role": payload["role"],
    }
    st.session_state["role"] = payload["role"]
    st.session_state["employee"] = payload.get("employee")


def logout_user(notice: Optional[str] = None) -> None:
    """Terminate the user session and wipe all user-specific state."""
    clear_session_state(notice)
    st.rerun()


def enforce_active_session() -> bool:
    """
    Re-validate the logged-in user against the database on every script run.
    Deactivated / deleted / role-changed accounts are logged out immediately.
    Returns True if the session is still valid.
    """
    user = st.session_state.get("user")
    role = st.session_state.get("role")
    if not user or not role:
        clear_session_state()
        return False
    reason = validate_session_user(user.get("id"), role)
    if reason:
        clear_session_state(reason)
        return False
    return True


def get_owned_active_audit(user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the in-progress audit draft only if it was created by this user; drop it otherwise."""
    draft = st.session_state.get("active_audit")
    if not draft:
        return None
    if draft.get("owner_user_id") != user.get("id"):
        st.session_state.pop("active_audit", None)
        return None
    return draft


def get_current_user() -> Optional[Dict[str, Any]]:
    return st.session_state.get("user")


def is_authenticated() -> bool:
    return st.session_state.get("authenticated", False)


def get_current_role() -> Optional[str]:
    return st.session_state.get("role")


def render_login_page() -> None:
    """Render the modern centered enterprise authentication card."""
    init_auth_session()

    # Remember-me was removed: it exposed the username in the URL. Drop any legacy parameter.
    if "user" in st.query_params:
        del st.query_params["user"]

    # Responsive centering layout (1 : 1.6 : 1 on desktop; CSS handles full width on mobile)
    _, center_col, _ = st.columns([1, 1.6, 1])

    with center_col:
        # Centered Brand Header inside Login Card
        st.markdown(
            f"""
            <div class="auth-header-card">
                <div class="auth-icon-badge">💳</div>
                <h1 class="auth-brand-title">{APP_NAME}</h1>
                <p class="auth-brand-subtitle">{APP_SUBTITLE}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        notice = st.session_state.pop(AUTH_NOTICE_KEY, None)
        if notice:
            st.error(f"⚠️ {notice}")

        # Clean segmented tabs for Sign In vs Employee Self-Registration
        tab_login, tab_register = st.tabs(["🔐 Sign In", "📝 Create Account"])

        # =========================================================
        # TAB 1: SIGN IN TO PORTAL
        # =========================================================
        with tab_login:
            with st.form("login_form", clear_on_submit=False):
                # Visible Label: Email or Username
                identifier = st.text_input(
                    "Work Email or Username",
                    placeholder="name@company.com or username",
                    help="Enter your registered corporate email or username",
                )

                # Visible Label: Password
                password = st.text_input(
                    "Password",
                    type="password",
                    placeholder="••••••••••••",
                    help="Enter your secure password",
                )

                # Visible Label: Role selection with readable Admin and Employee labels
                role_choice = st.radio(
                    "Select Account Role",
                    options=["Employee", "Admin"],
                    index=0,
                    horizontal=True,
                    help="Choose the portal role assigned to your account",
                )

                # Full-width Sign In button
                submit_login = st.form_submit_button(
                    "Sign In →",
                    width="stretch",
                    type="primary",
                )

                if submit_login:
                    # Clean input validation
                    clean_id = identifier.strip() if identifier else ""
                    clean_pwd = password.strip() if password else ""

                    if not clean_id:
                        st.error("⚠️ Please enter your work email or username.")
                    elif not clean_pwd:
                        st.error("⚠️ Please enter your password.")
                    else:
                        # Map readable role label to internal role string
                        expected_role = "admin" if role_choice == "Admin" else "employee"

                        success, msg, payload = authenticate_user(
                            identifier=clean_id,
                            password=password,
                            expected_role=expected_role,
                        )

                        if success and payload:
                            login_user(payload)
                            st.success(f"✓ Welcome back, {payload['username']}!")
                            st.rerun()
                        else:
                            # User-friendly guidance for role mismatch
                            if "reserved for" in msg.lower():
                                alternate_role = "Admin" if role_choice == "Employee" else "Employee"
                                st.error(
                                    f"⚠️ {msg} Did you mean to select **{alternate_role}** instead?"
                                )
                            else:
                                st.error(f"⚠️ {msg}")

        # =========================================================
        # TAB 2: EMPLOYEE REGISTRATION
        # =========================================================
        with tab_register:
            st.caption("Create an employee profile to submit and track corporate expense claims.")

            with st.form("register_form", clear_on_submit=False):
                col1, col2 = st.columns(2)
                with col1:
                    reg_username = st.text_input(
                        "Desired Username *",
                        placeholder="e.g. alex.smith",
                        help="Alphanumeric, at least 3 characters",
                    )
                    reg_email = st.text_input(
                        "Work Email Address *",
                        placeholder="alex.smith@company.com",
                        help="Official corporate email address",
                    )
                    reg_password = st.text_input(
                        "Password *",
                        type="password",
                        placeholder="Min 8 chars: upper, lower, digit, symbol",
                    )
                    reg_confirm_password = st.text_input(
                        "Confirm Password *",
                        type="password",
                        placeholder="Re-enter password",
                    )

                with col2:
                    reg_fullname = st.text_input(
                        "Full Legal Name *",
                        placeholder="e.g. Alex Smith",
                    )
                    reg_department = st.selectbox(
                        "Department *",
                        DEPARTMENTS,
                    )
                    reg_designation = st.text_input(
                        "Designation / Title *",
                        placeholder="e.g. Senior Software Engineer",
                    )
                    reg_phone = st.text_input(
                        "Contact Phone",
                        placeholder="+1 (555) 019-2834",
                    )

                submit_reg = st.form_submit_button(
                    "Create Account →",
                    width="stretch",
                    type="primary",
                )

                if submit_reg:
                    if reg_password != reg_confirm_password:
                        st.error("⚠️ Passwords do not match. Please re-enter carefully.")
                    elif not reg_username or not reg_email or not reg_fullname or not reg_designation:
                        st.error("⚠️ Please fill in all mandatory fields marked with an asterisk (*).")
                    else:
                        success, msg, payload = register_employee(
                            username=reg_username,
                            email=reg_email,
                            password=reg_password,
                            full_name=reg_fullname,
                            department=reg_department,
                            designation=reg_designation,
                            phone=reg_phone,
                        )

                        if success and payload:
                            st.success(
                                f"🎉 Registration successful! Your Employee ID is: **{payload['employee_code']}**.\n\n"
                                f"You can now switch to the **Sign In** tab and log in."
                            )
                        else:
                            st.error(f"⚠️ {msg}")
