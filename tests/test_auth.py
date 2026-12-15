"""
Test Authentication, Password Hashing, Registration, and Access Control
"""

from authentication.auth_service import (
    hash_password,
    verify_password,
    authenticate_user,
    register_employee,
)
from config import DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD


def test_password_hashing():
    """Verify bcrypt hash generation and validation."""
    raw = "SecureSecret!2026"
    hashed = hash_password(raw)
    assert hashed != raw
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_admin_authentication_success(temp_db):
    """Verify administrator login with default development credentials."""
    success, msg, payload = authenticate_user(
        identifier=DEFAULT_ADMIN_USERNAME,
        password=DEFAULT_ADMIN_PASSWORD,
        expected_role="admin",
        db_path=temp_db,
    )
    assert success is True
    assert payload is not None
    assert payload["role"] == "admin"
    assert payload["username"] == "admin"


def test_admin_authentication_invalid_password(temp_db):
    """Verify login failure on bad password."""
    success, msg, payload = authenticate_user(
        identifier=DEFAULT_ADMIN_USERNAME,
        password="IncorrectPassword!",
        db_path=temp_db,
    )
    assert success is False
    assert payload is None
    assert "Invalid username or password" in msg


def test_employee_registration_and_login(temp_db):
    """Verify full lifecycle of employee registration, employee code generation, and login."""
    reg_ok, reg_msg, reg_data = register_employee(
        username="claire.redfield",
        email="claire@company.com",
        password="ClairePassword!99",
        full_name="Claire Redfield",
        department="Operations",
        designation="Operations Manager",
        monthly_budget=4000.0,
        created_by_admin_id=1,  # admin-assigned budget (public sign-up uses the policy default)
        db_path=temp_db,
    )

    assert reg_ok is True
    assert reg_data["employee_code"].startswith("EMP-")
    assert reg_data["username"] == "claire.redfield"

    # Now authenticate employee
    auth_ok, auth_msg, auth_payload = authenticate_user(
        identifier="claire.redfield",
        password="ClairePassword!99",
        expected_role="employee",
        db_path=temp_db,
    )
    assert auth_ok is True
    assert auth_payload["role"] == "employee"
    assert auth_payload["employee"]["department"] == "Operations"
    assert float(auth_payload["employee"]["monthly_budget"]) == 4000.0


def test_registration_validation_rules(temp_db):
    """Verify duplicate usernames and invalid emails are rejected."""
    # Register first employee
    register_employee(
        username="unique.user",
        email="unique@company.com",
        password="ValidPass!123",
        full_name="Unique User",
        department="Finance & Accounting",
        designation="Analyst",
        db_path=temp_db,
    )

    # Attempt duplicate username
    ok1, msg1, _ = register_employee(
        username="unique.user",
        email="different@company.com",
        password="ValidPass!123",
        full_name="Other User",
        department="Finance & Accounting",
        designation="Analyst",
        db_path=temp_db,
    )
    assert ok1 is False
    assert "already taken" in msg1

    # Attempt invalid email format
    ok2, msg2, _ = register_employee(
        username="another.user",
        email="notanemail",
        password="ValidPass!123",
        full_name="Another User",
        department="Sales & BD",
        designation="Rep",
        db_path=temp_db,
    )
    assert ok2 is False
    assert "valid email" in msg2


def test_role_based_access_restriction(temp_db):
    """Verify employee cannot log into admin role."""
    register_employee(
        username="worker.bee",
        email="worker@company.com",
        password="WorkerPass!123",
        full_name="Worker Bee",
        department="Engineering",
        designation="Junior Developer",
        db_path=temp_db,
    )

    success, msg, payload = authenticate_user(
        identifier="worker.bee",
        password="WorkerPass!123",
        expected_role="admin",  # Restricted
        db_path=temp_db,
    )
    assert success is False
    assert "reserved for admins" in msg

