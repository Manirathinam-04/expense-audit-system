"""
Admin Package
Delegates to modules.admin.
"""

from modules.admin import (
    render_admin_dashboard,
    render_employee_management,
    render_budget_management,
)

__all__ = [
    "render_admin_dashboard",
    "render_employee_management",
    "render_budget_management",
]

