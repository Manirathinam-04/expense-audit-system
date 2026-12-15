"""
Authentication Service
Handles user authentication, password hashing, employee registration, and role verification.
"""

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, Tuple
from pathlib import Path
import bcrypt

try:
    from database.db_connection import (
        fetch_one,
        execute_commit,
        get_db_connection,
        log_activity,
    )
    from database.models import get_user_by_identifier, get_employee_by_user_id
    from authentication.authorization import AuthorizationError, require_admin
    from config import (
        DEFAULT_EMPLOYEE_MONTHLY_BUDGET,
        PASSWORD_MIN_LENGTH,
        MAX_FAILED_LOGIN_ATTEMPTS,
        LOGIN_ATTEMPT_WINDOW_MINUTES,
        LOCKOUT_MINUTES,
    )
except ImportError:
    from expense_audit_system.database.db_connection import (
        fetch_one,
        execute_commit,
        get_db_connection,
        log_activity,
    )
    from expense_audit_system.database.models import (
        get_user_by_identifier,
        get_employee_by_user_id,
    )
    from expense_audit_system.authentication.authorization import AuthorizationError, require_admin
    from expense_audit_system.config import (
        DEFAULT_EMPLOYEE_MONTHLY_BUDGET,
        PASSWORD_MIN_LENGTH,
        MAX_FAILED_LOGIN_ATTEMPTS,
        LOGIN_ATTEMPT_WINDOW_MINUTES,
        LOCKOUT_MINUTES,
    )


def hash_password(password: str) -> str:
    """Hash password using bcrypt with salt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plain text password against bcrypt hash."""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8")
        )
    except Exception:
        return False


def validate_email_format(email: str) -> bool:
    """Validate RFC-compliant email pattern."""
    pattern = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
    return bool(re.match(pattern, email.strip()))


GENERIC_LOGIN_ERROR = "Invalid username or password."
LOCKOUT_MESSAGE = (
    "Too many failed sign-in attempts. For your security, sign-in is temporarily locked. "
    "Please try again in {minutes} minute(s)."
)
# Hash compared against when the identifier is unknown, so response time does not reveal
# whether an account exists.
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password-for-timing", bcrypt.gensalt(rounds=12)).decode("utf-8")


def validate_password_strength(password: str) -> Optional[str]:
    """Return a user-facing error if the password violates the policy, else None."""
    if password is None or len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters long."
    if password != password.strip():
        return "Password must not start or end with spaces."
    checks = [
        (r"[a-z]", "a lowercase letter"),
        (r"[A-Z]", "an uppercase letter"),
        (r"\d", "a digit"),
        (r"[^A-Za-z0-9]", "a special character"),
    ]
    missing = [label for pattern, label in checks if not re.search(pattern, password)]
    if missing:
        return "Password must contain " + ", ".join(missing) + "."
    return None


# ---------------------------------------------------------------------------
# Failed-login tracking / lockout
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _attempt_key(identifier: str, user: Optional[Dict[str, Any]]) -> str:
    """One counter per account (username and email share it); unknown identifiers get their own."""
    if user:
        return f"user:{user['id']}"
    return f"id:{identifier.strip().lower()}"


def _lock_remaining_minutes(key: str, db_path: Optional[Path]) -> int:
    row = fetch_one("SELECT locked_until FROM login_attempts WHERE attempt_key = ?", (key,), db_path=db_path)
    if not row or not row["locked_until"]:
        return 0
    remaining = datetime.fromisoformat(row["locked_until"]) - _utcnow()
    seconds = remaining.total_seconds()
    return int(math.ceil(seconds / 60)) if seconds > 0 else 0


def _record_failed_attempt(key: str, db_path: Optional[Path]) -> bool:
    """Count a failure inside the rolling window. Returns True if the key is now locked."""
    now = _utcnow()
    window = timedelta(minutes=LOGIN_ATTEMPT_WINDOW_MINUTES)
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT failed_count, window_start FROM login_attempts WHERE attempt_key = ?", (key,)
        ).fetchone()
        if row and row["window_start"] and now - datetime.fromisoformat(row["window_start"]) <= window:
            count, window_start = row["failed_count"] + 1, row["window_start"]
        else:
            count, window_start = 1, now.isoformat()
        locked_until = (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat() \
            if count >= MAX_FAILED_LOGIN_ATTEMPTS else None
        conn.execute(
            """
            INSERT INTO login_attempts (attempt_key, failed_count, window_start, locked_until)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(attempt_key) DO UPDATE SET
                failed_count = excluded.failed_count,
                window_start = excluded.window_start,
                locked_until = excluded.locked_until
            """,
            (key, 0 if locked_until else count, window_start if not locked_until else None, locked_until),
        )
    return locked_until is not None


def _clear_failed_attempts(key: str, db_path: Optional[Path]) -> None:
    execute_commit("DELETE FROM login_attempts WHERE attempt_key = ?", (key,), db_path=db_path)


def authenticate_user(
    identifier: str,
    password: str,
    expected_role: Optional[str] = None,
    db_path: Optional[Path] = None
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Authenticate a user by username/email (case-insensitive) and password.

    - Failed attempts are counted per account (or per unknown identifier); after
      MAX_FAILED_LOGIN_ATTEMPTS failures inside the window, sign-in is locked for
      LOCKOUT_MINUTES - even with the correct password.
    - A wrong password always yields the same generic message, whether the account
      exists, is active or is deactivated. Account state is only disclosed to someone
      who proved knowledge of the correct password.
    Returns: (success: bool, message: str, user_payload: Optional[dict])
    """
    if not identifier or not password:
        return False, "Please provide both username/email and password.", None

    user = get_user_by_identifier(identifier, db_path=db_path)
    key = _attempt_key(identifier, user)

    locked_minutes = _lock_remaining_minutes(key, db_path)
    if locked_minutes:
        return False, LOCKOUT_MESSAGE.format(minutes=locked_minutes), None

    password_ok = verify_password(password, user["password_hash"] if user else _DUMMY_HASH)
    if not user or not password_ok:
        if _record_failed_attempt(key, db_path) and user:
            log_activity(user["id"], "ACCOUNT_LOCKED",
                         f"Sign-in locked after {MAX_FAILED_LOGIN_ATTEMPTS} failed attempts.", db_path=db_path)
        return False, GENERIC_LOGIN_ERROR, None

    _clear_failed_attempts(key, db_path)

    if not user["is_active"]:
        return False, "This account has been deactivated. Please contact an administrator.", None

    user_role = user["role"]
    if expected_role and user_role != expected_role:
        return False, f"Access denied: This portal is reserved for {expected_role}s.", None

    # Retrieve employee record if employee role
    employee_record = None
    if user_role == "employee":
        employee_record = get_employee_by_user_id(user["id"], db_path=db_path)
        if not employee_record:
            return False, "Employee profile record not found. Please contact an administrator.", None
        if employee_record["status"] != "Active":
            return False, "This account has been deactivated. Please contact an administrator.", None

    # Log successful login
    log_activity(
        user["id"],
        "USER_LOGIN",
        f"User '{user['username']}' ({user_role}) logged in successfully.",
        db_path=db_path
    )

    payload = {
        "user_id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "role": user_role,
        "is_active": user["is_active"],
        "employee": employee_record
    }

    return True, "Authentication successful.", payload


def register_employee(
    username: str,
    email: str,
    password: str,
    full_name: str,
    department: str,
    designation: str,
    phone: Optional[str] = None,
    monthly_budget: Optional[float] = None,
    created_by_admin_id: Optional[int] = None,
    db_path: Optional[Path] = None
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Register a new employee user account and profile.
    Can be called by employee self-registration or an admin.

    Budget policy: a custom monthly_budget is honoured ONLY when created_by_admin_id
    belongs to an active administrator (verified in the database). Self-registration
    always receives DEFAULT_EMPLOYEE_MONTHLY_BUDGET, whatever value is passed.
    """
    if created_by_admin_id is not None:
        try:
            require_admin(created_by_admin_id, db_path=db_path)
        except AuthorizationError as exc:
            return False, f"Not authorized to onboard employees: {exc}", None
        if monthly_budget is None:
            monthly_budget = DEFAULT_EMPLOYEE_MONTHLY_BUDGET
    else:
        monthly_budget = DEFAULT_EMPLOYEE_MONTHLY_BUDGET
    monthly_budget = float(monthly_budget)
    # Validation
    username = username.strip()
    email = email.strip().lower()
    full_name = full_name.strip()
    department = department.strip()
    designation = designation.strip()

    if len(username) < 3:
        return False, "Username must be at least 3 characters long.", None
    if not re.match(r"^[a-zA-Z0-9_.-]+$", username):
        return False, "Username can only contain letters, numbers, dots, and underscores.", None

    if not validate_email_format(email):
        return False, "Please enter a valid email address.", None

    password_error = validate_password_strength(password)
    if password_error:
        return False, password_error, None

    if len(full_name) < 2:
        return False, "Full name must be at least 2 characters long.", None

    if monthly_budget < 0:
        return False, "Monthly budget cannot be negative.", None

    # Check for existing username or email
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE lower(username) = lower(?)", (username,))
        if cursor.fetchone():
            return False, f"Username '{username}' is already taken.", None

        cursor.execute("SELECT id FROM users WHERE lower(email) = lower(?)", (email,))
        if cursor.fetchone():
            return False, f"Email '{email}' is already registered.", None

        # Generate unique employee code: EMP-XXXX
        cursor.execute("SELECT COUNT(*) FROM employees")
        total_emp = cursor.fetchone()[0]
        emp_code = f"EMP-{1001 + total_emp}"
        while True:
            cursor.execute("SELECT id FROM employees WHERE employee_code = ?", (emp_code,))
            if not cursor.fetchone():
                break
            total_emp += 1
            emp_code = f"EMP-{1001 + total_emp}"

        # Hash password and insert
        hashed = hash_password(password)

        cursor.execute(
            """
            INSERT INTO users (username, email, password_hash, role, is_active)
            VALUES (?, ?, ?, 'employee', 1)
            """,
            (username, email, hashed)
        )
        user_id = cursor.lastrowid

        cursor.execute(
            """
            INSERT INTO employees (
                user_id, employee_code, full_name, department, designation,
                monthly_budget, current_balance, phone, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Active')
            """,
            (user_id, emp_code, full_name, department, designation, monthly_budget, monthly_budget, phone)
        )
        employee_id = cursor.lastrowid

    log_desc = (
        f"New employee {full_name} ({emp_code}) registered by Admin ID {created_by_admin_id}."
        if created_by_admin_id
        else f"Employee {full_name} ({emp_code}) self-registered."
    )
    log_activity(created_by_admin_id or user_id, "EMPLOYEE_REGISTERED", log_desc, db_path=db_path)

    result_payload = {
        "user_id": user_id,
        "employee_id": employee_id,
        "employee_code": emp_code,
        "username": username,
        "email": email,
        "full_name": full_name,
        "department": department,
        "designation": designation,
        "monthly_budget": monthly_budget,
    }

    return True, f"Employee registered successfully! Generated Employee ID: {emp_code}", result_payload

