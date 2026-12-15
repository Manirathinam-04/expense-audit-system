"""
Dashboard Page
Reference Screen 4: KPI cards, Claim Status donut, Monthly Expenses bars and Recent Claims table.

Role behaviour:
- Admin: Executive overview across all employees, organization numbers, pending claim review.
- Employee: Personal dashboard, remaining budget utilization, personal claims history, and new expense filing.
"""

from datetime import date, datetime
from html import escape
import pandas as pd
import altair as alt
import streamlit as st

try:
    from config import CURRENCY_SYMBOL
    from database.models import (
        get_system_stats, get_all_claims, get_employee_by_user_id,
        get_employee_stats, get_claims_by_employee,
    )
    from modules.common.ui import page_header, banner, icon_circle, render_html, status_pill
except ImportError:
    from expense_audit_system.config import CURRENCY_SYMBOL
    from expense_audit_system.database.models import (
        get_system_stats, get_all_claims, get_employee_by_user_id,
        get_employee_stats, get_claims_by_employee,
    )
    from expense_audit_system.modules.ui import page_header, banner, icon_circle, render_html, status_pill

STATUS_COLORS = {"Approved": "#10B981", "Manual Review": "#F59E0B", "Rejected": "#EF4444"}


def _kpi(label: str, value, icon_name: str, tone: str, sub: str = "") -> str:
    sub_html = f'<div class="kpi-sub">{sub}</div>' if sub else ""
    return f"""
    <div class="kpi-card kpi-{tone}">
        {icon_circle(icon_name, tone, 32)}
        <div class="kpi-label">{label}</div>
        <div class="kpi-value">{value}</div>
        {sub_html}
    </div>"""


def _last_six_months(claims: list) -> pd.DataFrame:
    today = date.today()
    months = []
    y, m = today.year, today.month
    for _ in range(6):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    totals = {k: 0.0 for k in months}
    for c in claims:
        try:
            d = datetime.strptime(str(c["expense_date"])[:10], "%Y-%m-%d")
        except ValueError:
            continue
        if (d.year, d.month) in totals:
            totals[(d.year, d.month)] += float(c["amount"])
    return pd.DataFrame(
        [{"Month": date(y, m, 1).strftime("%b"), "Order": i, "Amount": totals[(y, m)]}
         for i, (y, m) in enumerate(months)]
    )


def render_dashboard_page(user: dict) -> None:
    """Render Reference Screen 4: Dashboard with role-specific views."""
    is_admin = user.get("role") == "admin"
    employee = None

    if is_admin:
        stats = get_system_stats()
        claims = get_all_claims()
        page_header(
            "Executive Dashboard",
            "Organization-wide expense reimbursement portfolio, audit throughput, and financial metrics."
        )
    else:
        employee = get_employee_by_user_id(user["id"])
        if not employee:
            st.error("No employee profile is linked to this account.")
            return
        stats = get_employee_stats(employee["id"])
        claims = get_claims_by_employee(employee["id"])
        page_header(
            "Employee Dashboard",
            f"Welcome back, {escape(str(employee['full_name']))} ({escape(str(employee['employee_code']))}) "
            f"&bull; {escape(str(employee['department']))}"
        )

    total = int(stats["total_claims"] or 0)
    approved = int(stats["approved_claims"] or 0)
    review = int(stats["pending_claims"] or 0)
    rejected = int(stats["rejected_claims"] or 0)

    # ---- 1. KPI cards (all values come from the database) ----
    if is_admin:
        k0, k1, k2, k3, k4 = st.columns(5)
        total_emp = int(stats.get("total_employees") or 0)
        active_emp = int(stats.get("active_employees") or 0)
        k0.markdown(_kpi("Total Employees", total_emp, "users", "blue", f"{active_emp} active"), unsafe_allow_html=True)
    else:
        k1, k2, k3, k4 = st.columns(4)
    k1.markdown(_kpi("Total Claims", total, "receipt", "blue", f"{CURRENCY_SYMBOL} {float(stats['total_amount']):,.0f} claimed"), unsafe_allow_html=True)
    k2.markdown(_kpi("Approved", approved, "check", "green", f"{CURRENCY_SYMBOL} {float(stats['approved_amount']):,.0f} reimbursed"), unsafe_allow_html=True)
    k3.markdown(_kpi("Manual Review", review, "alert", "amber", f"{CURRENCY_SYMBOL} {float(stats['pending_amount']):,.0f} pending"), unsafe_allow_html=True)
    k4.markdown(_kpi("Rejected", rejected, "x", "red", "Declined claims"), unsafe_allow_html=True)

    # ---- Employee Budget Utilization Strip ----
    if not is_admin:
        budget = float(employee["monthly_budget"])
        balance = float(employee["current_balance"])
        used_pct = min(100.0, max(0.0, (budget - balance) / budget * 100)) if budget > 0 else 0
        render_html(
            f"""
            <div class="budget-strip">
                <div class="budget-strip-head">
                    <span><strong>Monthly Budget used</strong> &bull; {CURRENCY_SYMBOL} {budget - balance:,.2f} of {CURRENCY_SYMBOL} {budget:,.2f} ({used_pct:.0f}% utilized)</span>
                    <span>Remaining Allowance: <strong class="tone-text-{'green' if balance > 0 else 'red'}">{CURRENCY_SYMBOL} {balance:,.2f}</strong></span>
                </div>
                <div class="budget-meter-track"><div class="budget-meter-fill" style="width:{used_pct:.1f}%;background:{'#EF4444' if used_pct >= 90 else '#10B981'};"></div></div>
            </div>
            """
        )

        col_btn1, _ = st.columns([1, 2.5])
        with col_btn1:
            if st.button("➕ Submit New Expense Claim", type="primary", width="stretch"):
                st.session_state["current_page"] = "Upload Invoice"
                st.rerun()

    # ---- Admin Quick Action Banner ----
    if is_admin and review > 0:
        render_html(
            f"""
            <div class="banner-box tone-amber" style="margin-top: 14px; display: flex; justify-content: space-between; align-items: center;">
                <div>
                    <strong>Action Required:</strong> You have <strong>{review} pending claims</strong> awaiting audit verification and approval.
                </div>
            </div>
            """
        )
        if st.button("⚖️ Open Audit Review Queue →", type="secondary"):
            st.session_state["current_page"] = "Audit Results"
            st.rerun()

    st.space("small")

    # ---- 2. Charts ----
    c_status, c_month = st.columns([1, 1.15])

    with c_status, st.container(border=True, key="card_status", height="stretch"):
        render_html('<h3 class="card-title">Claim Status</h3>')
        if total == 0:
            st.caption("No claims recorded yet.")
        else:
            df = pd.DataFrame([
                {"Status": "Approved", "Count": approved},
                {"Status": "Manual Review", "Count": review},
                {"Status": "Rejected", "Count": rejected},
            ])
            df = df[df["Count"] > 0]
            donut = alt.Chart(df).mark_arc(innerRadius=58, outerRadius=88, stroke="#FFFFFF", strokeWidth=2).encode(
                theta="Count:Q",
                color=alt.Color(
                    "Status:N",
                    scale=alt.Scale(domain=list(STATUS_COLORS), range=list(STATUS_COLORS.values())),
                    legend=None,
                ),
                tooltip=["Status", "Count"],
            )
            center = alt.Chart(pd.DataFrame([{"t": str(total)}])).mark_text(
                fontSize=26, fontWeight="bold", color="#102542", dy=-8
            ).encode(text="t:N")
            center_sub = alt.Chart(pd.DataFrame([{"t": "Total Claims"}])).mark_text(
                fontSize=11, color="#64748B", dy=14
            ).encode(text="t:N")

            ch, lg = st.columns([1.1, 1])
            with ch:
                st.altair_chart((donut + center + center_sub).properties(height=200), width="stretch")
            with lg:
                rows = ""
                for name, count in (("Approved", approved), ("Manual Review", review), ("Rejected", rejected)):
                    rows += (
                        f'<div class="legend-row"><span class="legend-dot" style="background:{STATUS_COLORS[name]}"></span>'
                        f'<span class="legend-name">{name}</span><span class="legend-pct">{count / total * 100:.0f}%</span></div>'
                    )
                render_html(f'<div class="legend-box">{rows}</div>')

    with c_month, st.container(border=True, key="card_monthly", height="stretch"):
        chart_title = "Monthly Organization Expenses" if is_admin else "My Monthly Expenses"
        render_html(f'<h3 class="card-title">{chart_title}</h3>')
        df_m = _last_six_months(claims)
        bars = alt.Chart(df_m).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color="#2375E8", size=26).encode(
            x=alt.X("Month:N", sort=alt.SortField("Order"), title=None, axis=alt.Axis(labelAngle=0, domain=False, ticks=False)),
            y=alt.Y("Amount:Q", title=None, axis=alt.Axis(format="~s", grid=True, gridColor="#EEF2F7", domain=False, ticks=False)),
            tooltip=["Month", alt.Tooltip("Amount:Q", format=",.2f", title=f"Amount ({CURRENCY_SYMBOL})")],
        ).properties(height=210).configure_view(stroke=None)
        st.altair_chart(bars, width="stretch")

    st.space("small")

    # ---- 3. Recent claims ----
    with st.container(border=True, key="card_recent"):
        table_title = "Recent Organization Claims" if is_admin else "My Expense History"
        render_html(f'<h3 class="card-title">{table_title}</h3>')
        if not claims:
            banner("No reimbursement claims submitted yet.", tone="info")
            return

        second_col = "Employee ID" if is_admin else "Category"
        head = f"<tr><th>Date</th><th>{second_col}</th><th>Vendor</th><th>Amount</th><th>Status</th></tr>"
        body = ""
        for c in claims[:8]:
            second = c.get("employee_code", "") if is_admin else c.get("category", "")
            body += (
                f"<tr><td>{escape(str(c['expense_date']))}</td><td>{escape(str(second))}</td>"
                f"<td>{escape(c['merchant_name'])}</td>"
                f"<td>{CURRENCY_SYMBOL} {float(c['amount']):,.2f}</td><td>{status_pill(c['status'])}</td></tr>"
            )
        render_html(f'<div class="table-wrap"><table class="recent-table"><thead>{head}</thead><tbody>{body}</tbody></table></div>')

        if len(claims) > 8:
            with st.expander(f"Show all {len(claims)} claims"):
                st.dataframe(
                    pd.DataFrame([{
                        "Ref #": c["claim_reference"],
                        "Date": c["expense_date"],
                        second_col: c.get("employee_code", "") if is_admin else c.get("category", ""),
                        "Vendor": c["merchant_name"],
                        "Amount": float(c["amount"]),
                        "Status": "Manual Review" if c["status"] in ("Pending", "Under Review") else c["status"],
                    } for c in claims]),
                    hide_index=True,
                    width="stretch",
                )
