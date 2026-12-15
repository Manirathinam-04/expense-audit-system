"""
Main Application Entry Point & Navigation Controller
Intelligent Employee Expense Reimbursement Audit System
Role-Based Navigation & Distinct Workflows:
- Admin: Executive Dashboard (default), Audit Review Queue, Employees, Budget Management, Settings
- Employee: Employee Dashboard (default), Upload Invoice, My Claims, Claim History, Profile / Settings
Routes are allow-listed per role on the server; pages outside a role's list are never rendered.
"""

import sys
from html import escape
from pathlib import Path
import streamlit as st

# Ensure project root is in Python module search path
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import (
    APP_NAME,
    APP_ICON,
    APP_SUBTITLE,
    APP_VERSION,
    ASSETS_DIR,
    CURRENCY_SYMBOL,
)
from database.db_connection import init_db
from database.models import get_employee_by_user_id
from authentication.login import (
    init_auth_session,
    is_authenticated,
    get_current_user,
    get_current_role,
    logout_user,
    render_login_page,
    enforce_active_session,
)

# Feature Module Imports - Role-Aligned Architecture
# Admin Modules
from modules.admin.employee_management import render_employee_management
from modules.admin.budget_management import render_budget_management

# Employee Modules
from modules.employee.home_upload import render_home_upload_page
from modules.employee.extracted_details import render_extracted_details_page
from modules.employee.claim_history import render_claim_history_page

# Common / Shared Modules
from modules.common.dashboard_view import render_dashboard_page
from modules.common.audit_results import render_audit_results_page
from modules.common.settings_view import render_settings_page
from modules.common.invoice_upload import cleanup_orphaned_uploads


def load_custom_css() -> None:
    """Inject bespoke enterprise stylesheet matching reference visual direction."""
    css_file = ASSETS_DIR / "style.css"
    if css_file.exists():
        with open(css_file, "r", encoding="utf-8") as f:
            st.markdown(f"<style>{f.read()}</style>", unsafe_allow_html=True)


# Role-specific navigation menus (page key -> sidebar label)
ADMIN_NAV = {
    "Dashboard": ":material/bar_chart: Executive Dashboard",
    "Audit Results": ":material/fact_check: Audit Review Queue",
    "Employee Management": ":material/group: Employees",
    "Budget Management": ":material/account_balance_wallet: Budget Management",
    "Settings": ":material/settings: Settings",
}

EMPLOYEE_NAV = {
    "Dashboard": ":material/home: Employee Dashboard",
    "Upload Invoice": ":material/upload_file: Upload Invoice",
    "Audit Results": ":material/fact_check: My Claims",
    "Claim History": ":material/history: Claim History",
    "Settings": ":material/person: Profile / Settings",
}

# Workflow pages reachable only from inside another page (not listed in the menu).
# Value = menu entry highlighted while the hidden page is open.
HIDDEN_ROUTES = {
    "admin": {},
    "employee": {"Extracted Details": "Upload Invoice"},
}

_PAGE_ALIASES = {
    "Home": "Upload Invoice",
    "Audit Review": "Audit Results",
    "My Dashboard": "Dashboard",
    "Submit Invoice": "Upload Invoice",
    "My Claims": "Audit Results",
}


def allowed_pages(role: str) -> list:
    """Server-side allow-list of page keys for a role."""
    nav = ADMIN_NAV if role == "admin" else EMPLOYEE_NAV
    return list(nav) + list(HIDDEN_ROUTES.get(role, {}))


@st.cache_resource(show_spinner=False)
def _startup_maintenance() -> list:
    """Once per server process: remove abandoned temporary uploads (unreferenced, > 24 h old)."""
    try:
        return cleanup_orphaned_uploads()
    except Exception as exc:  # maintenance must never block the app
        print(f"[Warning] Upload cleanup skipped: {exc}")
        return []


def _on_nav_change(nav_map: dict) -> None:
    label = st.session_state["sidebar_nav_radio"]
    st.session_state["current_page"] = next(k for k, v in nav_map.items() if v == label)


def render_sidebar_navigation(user: dict, role: str) -> str:
    """Dark navy sidebar: brand, role-specific menu, user card and sign out. Returns page key."""
    is_admin = role == "admin"
    nav_map = ADMIN_NAV if is_admin else EMPLOYEE_NAV
    pages = list(nav_map.keys())
    hidden = HIDDEN_ROUTES.get(role, {})

    # Role-based default landing page: both start on Dashboard
    default_page = "Dashboard"

    current = st.session_state.get("current_page", default_page)
    current = _PAGE_ALIASES.get(current, current)
    if current not in allowed_pages(role):
        current = default_page  # unknown or other-role page (e.g. manipulated session state)
    st.session_state["current_page"] = current

    # Keep radio in sync with state (hidden workflow pages highlight their parent entry)
    st.session_state["sidebar_nav_radio"] = nav_map[hidden.get(current, current)]

    with st.sidebar:
        st.markdown(
            """
            <div class="sidebar-brand-box">
                <div class="sidebar-brand-icon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.2"
                         stroke-linecap="round" stroke-linejoin="round">
                        <circle cx="12" cy="8" r="4"/><path d="M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1"/>
                    </svg>
                </div>
                <div class="sidebar-brand-title">Expense Audit<br>System</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.caption(f"{'ADMINISTRATOR CONTROLS' if is_admin else 'EMPLOYEE SELF-SERVICE'}")

        st.radio(
            "Navigation",
            [nav_map[p] for p in pages],
            label_visibility="collapsed",
            key="sidebar_nav_radio",
            on_change=_on_nav_change,
            args=(nav_map,),
        )

        # User card - built as compact HTML without blank or indented lines, because Streamlit
        # dedents Markdown and CommonMark would turn indented lines after a blank line into a
        # code block (raw <div>/<span> text). Every dynamic value is HTML-escaped.
        role_label = "Administrator" if is_admin else "Employee"
        role_pill_class = "role-pill-admin" if is_admin else "role-pill-emp"
        initials = "".join(part[0] for part in user["username"].replace(".", " ").split()[:2]).upper() or "U"

        display_name = str(user["username"])
        meta_rows = []
        if not is_admin:
            emp_info = get_employee_by_user_id(user["id"])
            if emp_info:
                display_name = str(emp_info["full_name"])
                meta_rows = [
                    ("Username", escape(str(user["username"])), ""),
                    ("Employee ID", escape(str(emp_info["employee_code"])), ""),
                    ("Balance", f"{CURRENCY_SYMBOL} {float(emp_info['current_balance']):,.2f}", "ok"),
                ]
        meta_html = ""
        if meta_rows:
            rows_html = ""
            for label, value, cls in meta_rows:
                cls_attr = f' class="{cls}"' if cls else ""
                rows_html += f"<div><span>{label}</span><strong{cls_attr}>{value}</strong></div>"
            meta_html = f'<div class="sidebar-user-meta">{rows_html}</div>'

        card_html = (
            '<div class="sidebar-user-card">'
            '<div class="sidebar-user-row">'
            f'<div class="sidebar-avatar {"avatar-admin" if is_admin else "avatar-emp"}">{escape(initials)}</div>'
            '<div style="min-width: 0;">'
            f'<div class="sidebar-user-name">{escape(display_name)}</div>'
            f'<span class="{role_pill_class}">{role_label}</span>'
            "</div></div>"
            f"{meta_html}"
            "</div>"
        )
        st.markdown(card_html, unsafe_allow_html=True)

        if st.button("Sign Out", icon=":material/logout:", width="stretch", type="secondary"):
            logout_user()

        st.markdown(
            f'<div class="sidebar-footer">Built with Streamlit &bull; v{APP_VERSION.split()[0]}</div>',
            unsafe_allow_html=True,
        )

    return current


def main() -> None:
    """Master application controller."""
    # 1. Streamlit Page Configuration
    st.set_page_config(
        page_title="Expense Audit System - Intelligent Reimbursement Audit",
        page_icon=APP_ICON,
        layout="wide",
        initial_sidebar_state="expanded",
    )

    # 2. Inject Enterprise Theme Matching Reference Screenshots
    load_custom_css()

    # 3. Ensure SQLite Database is Ready
    try:
        init_db()
    except Exception as e:
        st.error(f"Critical Database Initialization Error: {e}")
        st.stop()

    # 4. Check Authentication Session
    init_auth_session()

    if not is_authenticated():
        render_login_page()
        return

    # User is logged in
    user = get_current_user()
    role = get_current_role()

    if not user or not role:
        logout_user()
        return

    # Server-side re-validation on every run: deactivated/removed accounts lose access immediately
    if not enforce_active_session():
        render_login_page()
        return

    _startup_maintenance()

    # Render Left Dark Navy Sidebar Navigation (role-specific menu)
    page = render_sidebar_navigation(user, role)

    routes = {
        "Dashboard": render_dashboard_page,
        "Upload Invoice": render_home_upload_page,
        "Extracted Details": render_extracted_details_page,
        "Audit Results": render_audit_results_page,
        "Employee Management": render_employee_management,
        "Budget Management": render_budget_management,
        "Claim History": render_claim_history_page,
        "Settings": render_settings_page,
    }
    routes.get(page, render_dashboard_page)(user)


if __name__ == "__main__":
    main()
