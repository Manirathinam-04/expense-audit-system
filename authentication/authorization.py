"""
Authorization Guards
Backend (server-side) role and account-status checks used by sensitive operations.

Every guard re-reads the actor from the database, so a stale Streamlit session,
an edited form value, or a direct function call cannot bypass authorization.
"""

import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from database.db_connection import get_db_connection
except ImportError:
    from expense_audit_system.database.db_connection import get_db_connection


class AuthorizationError(PermissionError):
    """Raised when the acting user is not allowed to perform an operation."""


def _load_actor(conn: sqlite3.Connection, user_id: Optional[int]) -> Optional[Dict[str, Any]]:
    if user_id is None:
        return None
    row = conn.execute(
        """
        SELECT u.id AS user_id, u.username, u.role, u.is_active,
               e.id AS employee_id, e.status AS employee_status
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        WHERE u.id = ?
        """,
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def _check_active(actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not actor:
        raise AuthorizationError("Authentication required: unknown user.")
    if not actor["is_active"]:
        raise AuthorizationError("This account has been deactivated.")
    if actor["role"] == "employee":
        if actor["employee_id"] is None:
            raise AuthorizationError("Employee profile record not found.")
        if actor["employee_status"] != "Active":
            raise AuthorizationError("This employee account is inactive.")
    return actor


def get_active_actor(
    user_id: Optional[int],
    db_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Return the acting user's record or raise AuthorizationError if missing/inactive."""
    if conn is not None:
        return _check_active(_load_actor(conn, user_id))
    with get_db_connection(db_path) as own_conn:
        return _check_active(_load_actor(own_conn, user_id))


def require_admin(
    user_id: Optional[int],
    db_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Raise AuthorizationError unless user_id belongs to an active administrator."""
    actor = get_active_actor(user_id, db_path=db_path, conn=conn)
    if actor["role"] != "admin":
        raise AuthorizationError("Administrator privileges are required for this operation.")
    return actor


def resolve_claimant_employee_id(
    actor_user_id: Optional[int],
    requested_employee_id: Optional[int],
    db_path: Optional[Path] = None,
) -> int:
    """
    Decide which employee a new claim belongs to.
    Only active employees may submit claims, and always for their own profile (derived from
    the database, never from session/form data). A request for any other employee ID is
    rejected. Administrators review claims but cannot submit them.
    """
    with get_db_connection(db_path) as conn:
        actor = get_active_actor(actor_user_id, conn=conn)
        if actor["role"] != "employee":
            raise AuthorizationError("Only employees can submit expense claims.")
        own_id = actor["employee_id"]
        if requested_employee_id is not None and int(requested_employee_id) != own_id:
            raise AuthorizationError("Employees can only submit claims for their own profile.")
        return own_id


def require_employee(
    user_id: Optional[int],
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Raise AuthorizationError unless user_id belongs to an active employee."""
    actor = get_active_actor(user_id, db_path=db_path)
    if actor["role"] != "employee":
        raise AuthorizationError("This feature is available to employees only.")
    return actor


def validate_session_user(
    user_id: Optional[int],
    expected_role: Optional[str],
    db_path: Optional[Path] = None,
) -> Optional[str]:
    """
    Re-validate a logged-in session against the database.
    Returns None if the session is still valid, otherwise a user-facing reason.
    """
    try:
        actor = get_active_actor(user_id, db_path=db_path)
    except AuthorizationError:
        return "Your account is no longer active. Please contact an administrator."
    if expected_role and actor["role"] != expected_role:
        return "Your account permissions have changed. Please sign in again."
    return None
