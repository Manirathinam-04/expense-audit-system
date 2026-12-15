"""
Test Database Initialization, Schemas, and Relationships
"""

import sqlite3
from database.db_connection import fetch_one, execute_query, get_db_connection


def test_database_initialization(temp_db):
    """Verify that all core tables and default admin exist in newly initialized DB."""
    tables_res = execute_query(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;",
        db_path=temp_db,
    )
    table_names = {row["name"] for row in tables_res}

    assert "users" in table_names
    assert "employees" in table_names
    assert "expense_claims" in table_names
    assert "activity_logs" in table_names


def test_default_admin_seeded(temp_db):
    """Verify that default administrator account is created and active."""
    admin = fetch_one("SELECT * FROM users WHERE role = 'admin';", db_path=temp_db)
    assert admin is not None
    assert admin["username"] == "admin"
    assert admin["is_active"] == 1
    assert admin["password_hash"].startswith("$2b$") or admin["password_hash"].startswith("$2a$")


def test_foreign_key_enforcement(temp_db):
    """Verify foreign key constraint rejects invalid employee user_id."""
    with get_db_connection(temp_db) as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO employees (user_id, employee_code, full_name, department, designation)
                VALUES (99999, 'EMP-INVALID', 'Ghost User', 'Engineering', 'Dev')
                """
            )
            raised = False
        except sqlite3.IntegrityError:
            raised = True

        assert raised, "Foreign key constraint was not enforced for non-existent user_id!"

