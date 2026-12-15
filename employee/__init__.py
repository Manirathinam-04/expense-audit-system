"""
Employee Package
Delegates to modules.employee.
"""

from modules.employee import (
    render_employee_dashboard,
    render_home_upload_page,
    render_extracted_details_page,
    render_claim_history_page,
)

__all__ = [
    "render_employee_dashboard",
    "render_home_upload_page",
    "render_extracted_details_page",
    "render_claim_history_page",
]

