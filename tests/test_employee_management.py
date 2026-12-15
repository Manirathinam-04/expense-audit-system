"""
Test Employee Management, Profile Editing, Budgets, and Activation Toggles
"""

from authentication.auth_service import register_employee, authenticate_user
from database.models import (
    get_all_employees,
    get_employee_by_id,
    update_employee_details,
    update_employee_budget,
    toggle_employee_status,
)


def test_admin_employee_onboarding_and_directory(temp_db):
    """Admin onboards employee and retrieves from workforce directory."""
    ok, _, emp_meta = register_employee(
        username="leon.kennedy",
        email="leon@company.com",
        password="LeonPassword!123",
        full_name="Leon Kennedy",
        department="Legal & Compliance",
        designation="Compliance Officer",
        monthly_budget=5000.0,
        created_by_admin_id=1,
        db_path=temp_db,
    )
    assert ok is True

    employees = get_all_employees(department="Legal & Compliance", db_path=temp_db)
    assert len(employees) == 1
    assert employees[0]["full_name"] == "Leon Kennedy"
    assert employees[0]["employee_code"] == emp_meta["employee_code"]


def test_update_employee_details(temp_db):
    """Verify editing employee personal profile."""
    _, _, emp_meta = register_employee(
        username="ada.wong",
        email="ada@company.com",
        password="AdaPassword!123",
        full_name="Ada Wong",
        department="Marketing & Growth",
        designation="Growth Lead",
        db_path=temp_db,
    )

    emp_id = emp_meta["employee_id"]

    update_employee_details(
        employee_id=emp_id,
        full_name="Ada Wong-Valentine",
        department="Product & Design",
        designation="Principal Product Manager",
        phone="+1 555-888-9999",
        db_path=temp_db,
        actor_user_id=1,  # seeded admin (admin-only operation)
    )

    updated = get_employee_by_id(emp_id, db_path=temp_db)
    assert updated["full_name"] == "Ada Wong-Valentine"
    assert updated["department"] == "Product & Design"
    assert updated["designation"] == "Principal Product Manager"
    assert updated["phone"] == "+1 555-888-9999"


def test_manage_employee_budget(temp_db):
    """Verify updating monthly budget limit and current balance."""
    _, _, emp_meta = register_employee(
        username="chris.redfield",
        email="chris@company.com",
        password="ChrisPassword!123",
        full_name="Chris Redfield",
        department="Engineering",
        designation="Staff Architect",
        monthly_budget=3000.0,
        db_path=temp_db,
    )

    emp_id = emp_meta["employee_id"]

    # Adjust budget and balance
    update_employee_budget(
        employee_id=emp_id,
        monthly_budget=6000.0,
        current_balance=4500.0,
        db_path=temp_db,
        actor_user_id=1,  # seeded admin (admin-only operation)
    )

    updated = get_employee_by_id(emp_id, db_path=temp_db)
    assert float(updated["monthly_budget"]) == 6000.0
    assert float(updated["current_balance"]) == 4500.0


def test_activate_and_deactivate_employee(temp_db):
    """Verify deactivation locks out login, and reactivation restores access."""
    _, _, emp_meta = register_employee(
        username="jill.valentine",
        email="jill@company.com",
        password="JillPassword!123",
        full_name="Jill Valentine",
        department="Operations",
        designation="Security Specialist",
        db_path=temp_db,
    )

    emp_id = emp_meta["employee_id"]

    # Deactivate
    toggle_employee_status(emp_id, "Inactive", db_path=temp_db, actor_user_id=1)

    # Login should now fail
    auth_ok, msg, _ = authenticate_user(
        identifier="jill.valentine",
        password="JillPassword!123",
        db_path=temp_db,
    )
    assert auth_ok is False
    assert "deactivated" in msg.lower() or "inactive" in msg.lower()

    # Reactivate
    toggle_employee_status(emp_id, "Active", db_path=temp_db, actor_user_id=1)

    # Login should succeed
    auth_ok2, _, payload = authenticate_user(
        identifier="jill.valentine",
        password="JillPassword!123",
        db_path=temp_db,
    )
    assert auth_ok2 is True
    assert payload["employee"]["status"] == "Active"

