"""
Budget Management Page (administrators only)
Database-backed overview of every employee's monthly budget, available balance,
approved / pending totals and a reconciliation check, plus a controlled budget update form.

Reconciliation rule: available balance should equal monthly budget - approved claims.
A mismatch is only *flagged* here; balances are never changed automatically.
"""

from html import escape
import pandas as pd
import streamlit as st

try:
    from config import CURRENCY_SYMBOL
    from database.models import get_all_employees, update_employee_budget
    from database.db_connection import log_activity
    from authentication.authorization import AuthorizationError, require_admin
    from modules.common.ui import page_header, banner, render_html, kv_rows
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL
    from expense_audit_system.database.models import get_all_employees, update_employee_budget
    from expense_audit_system.database.db_connection import log_activity
    from expense_audit_system.authentication.authorization import AuthorizationError, require_admin
    from expense_audit_system.modules.ui import page_header, banner, render_html, kv_rows

RECONCILE_TOLERANCE = 0.005


def budget_rows(db_path=None) -> list:
    """One dict per employee with budget figures and the reconciliation flag (pure DB data)."""
    rows = []
    for e in get_all_employees(db_path=db_path):
        budget = float(e["monthly_budget"] or 0)
        balance = float(e["current_balance"] or 0)
        approved = float(e["total_reimbursed"] or 0)
        pending = float(e["total_pending"] or 0)
        expected = budget - approved
        rows.append({
            "id": e["id"],
            "employee_code": e["employee_code"],
            "full_name": e["full_name"],
            "department": e["department"],
            "status": e["status"],
            "monthly_budget": budget,
            "current_balance": balance,
            "approved_total": approved,
            "pending_total": pending,
            "utilization_pct": (approved / budget * 100) if budget > 0 else 0.0,
            "expected_balance": expected,
            "reconciled": abs(expected - balance) < RECONCILE_TOLERANCE,
        })
    return rows


def render_budget_management(user: dict) -> None:
    """Render the admin Budget Management page."""
    try:
        require_admin(user.get("id"))
    except AuthorizationError as exc:
        st.error(f"⛔ Access denied: {exc}")
        return

    page_header(
        "Budget Management",
        "Monthly reimbursement budgets, available balances and reconciliation for every employee.",
    )

    rows = budget_rows()
    if not rows:
        banner("No employees registered yet.", tone="info")
        return

    total_budget = sum(r["monthly_budget"] for r in rows)
    total_balance = sum(r["current_balance"] for r in rows)
    total_approved = sum(r["approved_total"] for r in rows)
    total_pending = sum(r["pending_total"] for r in rows)
    mismatches = [r for r in rows if not r["reconciled"]]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Monthly Budget", f"{CURRENCY_SYMBOL} {total_budget:,.2f}")
    c2.metric("Total Available Balance", f"{CURRENCY_SYMBOL} {total_balance:,.2f}")
    c3.metric("Approved Reimbursements", f"{CURRENCY_SYMBOL} {total_approved:,.2f}")
    c4.metric("Pending Review", f"{CURRENCY_SYMBOL} {total_pending:,.2f}")

    if mismatches:
        codes = escape(", ".join(str(r["employee_code"]) for r in mismatches))
        banner(
            f"<strong>{len(mismatches)} employee balance(s) do not reconcile</strong> "
            f"(balance ≠ budget − approved claims): {codes}. Balances are not changed automatically; "
            "review them and correct them below or with the maintenance tool.",
            tone="warning",
        )
    else:
        banner("All employee balances reconcile with their approved claims.", tone="success")

    df = pd.DataFrame([
        {
            "Employee ID": r["employee_code"],
            "Name": r["full_name"],
            "Department": r["department"],
            "Status": r["status"],
            f"Monthly Budget ({CURRENCY_SYMBOL})": round(r["monthly_budget"], 2),
            f"Available Balance ({CURRENCY_SYMBOL})": round(r["current_balance"], 2),
            f"Approved ({CURRENCY_SYMBOL})": round(r["approved_total"], 2),
            f"Pending ({CURRENCY_SYMBOL})": round(r["pending_total"], 2),
            "Utilization %": round(r["utilization_pct"], 1),
            "Reconciled": "Yes" if r["reconciled"] else
                          f"No (expected {CURRENCY_SYMBOL} {r['expected_balance']:,.2f})",
        }
        for r in rows
    ])
    st.dataframe(df, hide_index=True, width="stretch")

    # ---- Controlled budget update ----
    with st.container(border=True, key="card_budget_update"):
        render_html('<h3 class="card-title">Update Employee Budget</h3>')
        lookup = {r["id"]: r for r in rows}
        emp_id = st.selectbox(
            "Employee",
            list(lookup),
            format_func=lambda i: f"{lookup[i]['employee_code']} — {lookup[i]['full_name']}",
            key="budget_mgmt_employee",
        )
        sel = lookup[emp_id]
        render_html(kv_rows([
            ("Approved claims", f"{CURRENCY_SYMBOL} {sel['approved_total']:,.2f}"),
            ("Pending claims", f"{CURRENCY_SYMBOL} {sel['pending_total']:,.2f}"),
            ("Reconciled balance", f"{CURRENCY_SYMBOL} {sel['expected_balance']:,.2f}"),
        ], strong=False))
        with st.form(f"budget_mgmt_form_{emp_id}"):
            new_budget = st.number_input(
                f"Monthly Budget ({CURRENCY_SYMBOL})", min_value=0.0, max_value=10_000_000.0,
                value=float(sel["monthly_budget"]), step=500.0,
            )
            new_balance = st.number_input(
                f"Available Balance ({CURRENCY_SYMBOL})", min_value=0.0, max_value=10_000_000.0,
                value=float(sel["current_balance"]), step=500.0,
            )
            saved = st.form_submit_button("Save Budget", type="primary")
        if saved:
            try:
                update_employee_budget(emp_id, float(new_budget), float(new_balance), actor_user_id=user["id"])
            except (AuthorizationError, ValueError) as exc:
                st.error(f"⚠️ Budget not updated: {exc}")
            else:
                log_activity(
                    user["id"], "BUDGET_UPDATED",
                    f"Budget for {sel['employee_code']} set to {CURRENCY_SYMBOL}{new_budget:,.2f}, "
                    f"balance {CURRENCY_SYMBOL}{new_balance:,.2f} "
                    f"(was {CURRENCY_SYMBOL}{sel['monthly_budget']:,.2f} / {CURRENCY_SYMBOL}{sel['current_balance']:,.2f})",
                )
                st.success(f"✓ Budget updated for {sel['employee_code']}.")
                st.rerun()
