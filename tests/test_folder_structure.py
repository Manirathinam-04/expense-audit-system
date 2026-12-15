"""
Unit Tests for Role-Aligned Folder Structure
Verifies:
1. modules.admin separation
2. modules.employee separation
3. modules.common shared services
4. Top-level package facades (admin, employee)
5. Backward-compatibility shims
"""


def test_admin_modules_import():
    """Verify all admin modules are cleanly accessible from modules.admin."""
    from modules.admin import (
        render_admin_dashboard,
        render_employee_management,
        render_budget_management,
    )
    from modules.admin.admin_dashboard import render_admin_dashboard as rad
    from modules.admin.employee_management import render_employee_management as rem
    from modules.admin.budget_management import render_budget_management as rbm

    assert callable(render_admin_dashboard)
    assert callable(render_employee_management)
    assert callable(render_budget_management)
    assert render_admin_dashboard is rad
    assert render_employee_management is rem
    assert render_budget_management is rbm


def test_employee_modules_import():
    """Verify all employee modules are cleanly accessible from modules.employee."""
    from modules.employee import (
        render_employee_dashboard,
        render_home_upload_page,
        render_extracted_details_page,
        render_claim_history_page,
    )
    from modules.employee.employee_dashboard import render_employee_dashboard as red
    from modules.employee.home_upload import render_home_upload_page as rhu
    from modules.employee.extracted_details import render_extracted_details_page as redp
    from modules.employee.claim_history import render_claim_history_page as rch

    assert callable(render_employee_dashboard)
    assert callable(render_home_upload_page)
    assert callable(render_extracted_details_page)
    assert callable(render_claim_history_page)
    assert render_employee_dashboard is red
    assert render_home_upload_page is rhu
    assert render_extracted_details_page is redp
    assert render_claim_history_page is rch


def test_common_modules_import():
    """Verify shared services are cleanly accessible from modules.common."""
    from modules.common import (
        page_header,
        banner,
        validate_invoice_file,
        save_invoice_file,
        render_dashboard_page,
        render_audit_results_page,
        render_settings_page,
    )

    assert callable(page_header)
    assert callable(banner)
    assert callable(validate_invoice_file)
    assert callable(save_invoice_file)
    assert callable(render_dashboard_page)
    assert callable(render_audit_results_page)
    assert callable(render_settings_page)


def test_root_level_package_facades():
    """Verify top-level admin and employee packages work seamlessly."""
    import admin
    import employee

    assert hasattr(admin, "render_admin_dashboard")
    assert hasattr(admin, "render_employee_management")
    assert hasattr(admin, "render_budget_management")

    assert hasattr(employee, "render_employee_dashboard")
    assert hasattr(employee, "render_home_upload_page")
    assert hasattr(employee, "render_extracted_details_page")
    assert hasattr(employee, "render_claim_history_page")


def test_backward_compatibility_shims():
    """Verify legacy flat imports continue to work without breaking changes."""
    from modules.admin_dashboard import render_admin_dashboard
    from modules.employee_dashboard import render_employee_dashboard
    from modules.budget_management import render_budget_management
    from modules.employee_management import render_employee_management
    from modules.home_upload import render_home_upload_page
    from modules.extracted_details import render_extracted_details_page
    from modules.claim_history import render_claim_history_page
    from modules.invoice_upload import validate_invoice_file
    from modules.ui import page_header

    assert callable(render_admin_dashboard)
    assert callable(render_employee_dashboard)
    assert callable(render_budget_management)
    assert callable(render_employee_management)
    assert callable(render_home_upload_page)
    assert callable(render_extracted_details_page)
    assert callable(render_claim_history_page)
    assert callable(validate_invoice_file)
    assert callable(page_header)

