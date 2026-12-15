"""
Admin Modules Package
Dedicated administrative features:
- admin_dashboard: Executive command center, audit metrics, activity trails
- employee_management: Workforce directory, employee onboarding, budget & status
- budget_management: Organization budget oversight, department allocations, adjustments
"""

from modules.admin.admin_dashboard import render_admin_dashboard
from modules.admin.employee_management import render_employee_management
from modules.admin.budget_management import render_budget_management

__all__ = [
    "render_admin_dashboard",
    "render_employee_management",
    "render_budget_management",
]

