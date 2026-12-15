"""
Common / Shared Modules Package
Shared application components and utility services:
- ui: Reusable CSS helpers, pills, KPI cards, banners, icons
- invoice_upload: Receipt validation, disk storage, file size/type sanitization, cleanup
- dashboard_view: Unified dashboard router dispatching to role-based views
- audit_results: Verification checks, multi-agent audit results, admin approval queue
- settings_view: Shared user settings, profile management, password updates
"""

from modules.common.ui import (
    page_header,
    banner,
    icon,
    icon_circle,
    kv_rows,
    render_html,
    status_pill,
    status_label,
    money,
)
from modules.common.invoice_upload import (
    validate_invoice_file,
    save_invoice_file,
    cleanup_orphaned_uploads,
    render_invoice_preview,
    render_claim_invoice,
)
from modules.common.dashboard_view import render_dashboard_page
from modules.common.audit_results import render_audit_results_page
from modules.common.settings_view import render_settings_page

__all__ = [
    "page_header",
    "banner",
    "icon",
    "icon_circle",
    "kv_rows",
    "render_html",
    "status_pill",
    "status_label",
    "money",
    "validate_invoice_file",
    "save_invoice_file",
    "cleanup_orphaned_uploads",
    "render_invoice_preview",
    "render_claim_invoice",
    "render_dashboard_page",
    "render_audit_results_page",
    "render_settings_page",
]

