"""
Shared UI helpers used by every screen so Employee and Admin views share
one visual language (matches the reference screenshots).
"""

from html import escape
from typing import Iterable, Optional, Tuple

import streamlit as st

# Inline SVG icons (stroke-based, inherit currentColor)
_ICON_PATHS = {
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "alert": '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "info": '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
    "receipt": '<path d="M4 2v20l3-2 3 2 3-2 3 2 3-2 1 .7V2l-1 .7-3-2-3 2-3-2-3 2-3-2z"/><line x1="8" y1="8" x2="16" y2="8"/><line x1="8" y1="12" x2="16" y2="12"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/>',
    "users": '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.9"/><path d="M16 3.1a4 4 0 0 1 0 7.8"/>',
    "wallet": '<rect x="2" y="6" width="20" height="14" rx="2"/><path d="M16 13h2"/><path d="M2 10h20"/>',
}


def icon(name: str, size: int = 18) -> str:
    """Return an inline SVG icon."""
    path = _ICON_PATHS.get(name, _ICON_PATHS["info"])
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="2.4" stroke-linecap="round" '
        f'stroke-linejoin="round">{path}</svg>'
    )


def icon_circle(name: str, tone: str = "blue", size: int = 34) -> str:
    """Coloured round badge with an icon (tone: blue | green | amber | red)."""
    return (
        f'<span class="icon-circle tone-{tone}" style="width:{size}px;height:{size}px;">'
        f"{icon(name, int(size * 0.5))}</span>"
    )


def render_html(html: str) -> None:
    st.markdown(html, unsafe_allow_html=True)


def page_header(title: str, subtitle: str = "", centered: bool = False) -> None:
    align = " page-head-center" if centered else ""
    sub = f'<p class="main-page-subtitle">{subtitle}</p>' if subtitle else ""
    render_html(
        f'<div class="page-title-section{align}"><h1 class="main-page-title">{title}</h1>{sub}</div>'
    )


def status_label(raw_status: str) -> str:
    """Map database status onto the three display outcomes."""
    if raw_status in ("Pending", "Under Review"):
        return "Manual Review"
    return raw_status or "Manual Review"


def status_pill(raw_status: str) -> str:
    label = status_label(raw_status)
    tone = {"Approved": "green", "Rejected": "red"}.get(label, "amber")
    return f'<span class="status-pill pill-{tone}">{escape(label)}</span>'


def kv_rows(rows: Iterable[Tuple[str, str]], strong: bool = True) -> str:
    """Label : value rows (as in the 'Extracted Details' and 'Budget Summary' cards)."""
    cls = "kv-value strong" if strong else "kv-value"
    body = "".join(
        f'<div class="kv-row"><span class="kv-label">{label}</span>'
        f'<span class="kv-sep">:</span><span class="{cls}">{value}</span></div>'
        for label, value in rows
    )
    return f'<div class="kv-list">{body}</div>'


def banner(message: str, tone: str = "info", icon_name: Optional[str] = None) -> None:
    """Soft coloured banner (tone: info | success | warning | danger)."""
    default_icon = {"success": "check", "warning": "alert", "danger": "alert"}.get(tone, "info")
    render_html(
        f'<div class="soft-banner banner-{tone}">{icon(icon_name or default_icon, 18)}'
        f"<div>{message}</div></div>"
    )


def escape_markdown(text) -> str:
    """Neutralise Markdown/HTML syntax in user data shown via st.success/st.write etc."""
    out = escape(str(text))
    for ch in "\\`*_{}[]()#+-.!|~>":
        out = out.replace(ch, "\\" + ch)
    return out


def money(symbol: str, value: float) -> str:
    """Format currency, keeping the sign in front of the symbol (e.g. - ₹ 500)."""
    sign = "- " if value < 0 else ""
    return f"{sign}{symbol} {abs(value):,.2f}"
