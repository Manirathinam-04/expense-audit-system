"""
Claim History Page (employees only)
Lists the signed-in employee's own claims with status, decision date and the
administrator's remarks / rejection reason. Data is read from the database only.
"""

import pandas as pd
import streamlit as st

try:
    from config import CURRENCY_SYMBOL
    from database.models import get_employee_by_user_id, get_claims_by_employee
    from authentication.authorization import AuthorizationError, require_employee
    from modules.common.ui import page_header, banner, status_label
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL
    from expense_audit_system.database.models import get_employee_by_user_id, get_claims_by_employee
    from expense_audit_system.authentication.authorization import AuthorizationError, require_employee
    from expense_audit_system.modules.ui import page_header, banner, status_label

STATUS_FILTERS = ["All", "Approved", "Rejected", "Manual Review"]


def render_claim_history_page(user: dict) -> None:
    """Render the employee's own claim history."""
    try:
        require_employee(user.get("id"))
    except AuthorizationError as exc:
        st.error(f"⛔ Access denied: {exc}")
        return

    page_header("Claim History", "All expense claims you have submitted and their outcome.")

    employee = get_employee_by_user_id(user["id"])
    if not employee:
        st.error("No employee profile is linked to this account.")
        return

    claims = get_claims_by_employee(employee["id"])
    if not claims:
        banner("You have not submitted any claims yet.", tone="info")
        return

    chosen = st.selectbox("Filter by status", STATUS_FILTERS, key="claim_history_filter")
    if chosen != "All":
        claims = [c for c in claims if status_label(c["status"]) == chosen]

    if not claims:
        banner(f"No {chosen.lower()} claims.", tone="info")
        return

    df = pd.DataFrame([
        {
            "Claim Ref": c["claim_reference"],
            "Expense Date": str(c["expense_date"]),
            "Vendor": c["merchant_name"],
            "Category": c["category"],
            f"Amount ({CURRENCY_SYMBOL})": round(float(c["amount"]), 2),
            "Status": status_label(c["status"]),
            "Decision Date (UTC)": str(c["reviewed_at"]) if c.get("reviewed_at") else "—",
            "Remarks / Rejection Reason": c.get("admin_remarks") or "—",
            "Invoice": c.get("invoice_filename") or "—",
        }
        for c in claims
    ])
    st.dataframe(df, hide_index=True, width="stretch")
    total = sum(float(c["amount"]) for c in claims)
    st.caption(f"{len(claims)} claim(s) · {CURRENCY_SYMBOL} {total:,.2f} in total")
