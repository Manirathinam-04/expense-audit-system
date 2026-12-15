"""
Employee Modules Package
Dedicated employee self-service features:
- employee_dashboard: Personal dashboard, remaining budget utilization, recent claims
- home_upload: Invoice and receipt submission screen
- extracted_details: Preview and review extracted receipt parameters
- claim_history: Employee expense claim records and reimbursement tracking
"""

from modules.employee.employee_dashboard import render_employee_dashboard
from modules.employee.home_upload import render_home_upload_page
from modules.employee.extracted_details import render_extracted_details_page
from modules.employee.claim_history import render_claim_history_page

__all__ = [
    "render_employee_dashboard",
    "render_home_upload_page",
    "render_extracted_details_page",
    "render_claim_history_page",
]

