"""
Test Login Component Session Lifecycle, Helpers, and Role-Based Redirection
"""

import streamlit as st
from authentication.login import (
    init_auth_session,
    login_user,
    logout_user,
    is_authenticated,
    get_current_user,
    get_current_role,
)
from authentication.auth_service import authenticate_user


def test_session_state_lifecycle():
    """Verify session state initialization and login/logout mechanics."""
    init_auth_session()
    assert is_authenticated() is False
    assert get_current_user() is None
    assert get_current_role() is None

    # Simulate payload
    mock_payload = {
        "user_id": 1,
        "username": "admin",
        "email": "admin@expenseaudit.local",
        "role": "admin",
        "employee": None,
    }

    login_user(mock_payload)
    assert is_authenticated() is True
    assert get_current_role() == "admin"
    assert get_current_user()["username"] == "admin"


def test_role_selection_mapping(temp_db):
    """Verify that selecting Admin or Employee matches expected role constraints."""
    # Test admin with Admin selection
    success, msg, payload = authenticate_user(
        identifier="admin",
        password="Admin@Audit2026!",
        expected_role="admin",
        db_path=temp_db,
    )
    assert success is True
    assert payload["role"] == "admin"

    # Test admin with Employee selection (should fail role constraint)
    bad_role_ok, bad_role_msg, _ = authenticate_user(
        identifier="admin",
        password="Admin@Audit2026!",
        expected_role="employee",
        db_path=temp_db,
    )
    assert bad_role_ok is False
    assert "reserved for employees" in bad_role_msg.lower()

