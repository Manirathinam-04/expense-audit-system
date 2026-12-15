"""
Database Models & Domain Data Access Layer
Provides clean object wrappers and database operations for users, employees, claims, and logs.
"""

from dataclasses import dataclass
from datetime import datetime, date
from typing import Optional, List, Dict, Any
from pathlib import Path

try:
    from database.db_connection import (
        execute_query,
        fetch_one,
        execute_commit,
        log_activity,
        get_db_connection,
    )
except ImportError:
    from expense_audit_system.database.db_connection import (
        execute_query,
        fetch_one,
        execute_commit,
        log_activity,
        get_db_connection,
    )

try:
    from authentication.authorization import (
        AuthorizationError,
        require_admin,
        get_active_actor,
        resolve_claimant_employee_id,
    )
    from config import CURRENCY_CODE
except ImportError:
    from expense_audit_system.authentication.authorization import (
        AuthorizationError,
        require_admin,
        get_active_actor,
        resolve_claimant_employee_id,
    )
    from expense_audit_system.config import CURRENCY_CODE


class ClaimUpdateError(ValueError):
    """Raised when a claim status transition is not allowed."""


class InsufficientBudgetError(ClaimUpdateError):
    """Raised when approving a claim would exceed the employee's available balance."""


class ClaimAlreadyFinalizedError(ClaimUpdateError):
    """Raised when a decision is attempted on a claim that is already Approved or Rejected."""


VALID_CLAIM_STATUSES = ("Pending", "Approved", "Rejected", "Under Review")
# Statuses that represent an administrator's final decision.
FINAL_CLAIM_STATUSES = ("Approved", "Rejected")
# Statuses shown as "Manual Review" (awaiting an administrator decision).
OPEN_CLAIM_STATUSES = ("Pending", "Under Review")
MAX_REMARKS_LENGTH = 1000
INVALID_DOCUMENT_MESSAGE = "Invalid document. Only genuine invoices and receipts can be submitted."
# Also enforced in SQLite by trigger trg_claims_reject_invalid_documents (migration 6).
INVALID_DOCUMENT_STATUSES = ("IDENTITY_DOCUMENT", "NON_INVOICE")


class RejectionReasonRequiredError(ClaimUpdateError):
    """Raised when a claim is rejected without a reason."""


@dataclass
class User:
    id: int
    username: str
    email: str
    password_hash: str
    role: str
    is_active: bool
    created_at: str
    updated_at: str


@dataclass
class Employee:
    id: int
    user_id: int
    employee_code: str
    full_name: str
    department: str
    designation: str
    monthly_budget: float
    current_balance: float
    phone: Optional[str]
    status: str
    created_at: str
    updated_at: str


@dataclass
class ExpenseClaim:
    id: int
    claim_reference: str
    employee_id: int
    category: str
    amount: float
    currency: str
    expense_date: str
    merchant_name: str
    description: Optional[str]
    invoice_path: str
    invoice_filename: str
    invoice_file_size: int
    invoice_mime_type: str
    status: str
    audit_notes: Optional[str]
    admin_remarks: Optional[str]
    submitted_at: str
    reviewed_at: Optional[str]
    reviewed_by: Optional[int]


# ==========================================
# User & Authentication Model Methods
# ==========================================

def get_user_by_id(user_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    sql = "SELECT * FROM users WHERE id = ?"
    return fetch_one(sql, (user_id,), db_path=db_path)


def get_user_by_identifier(identifier: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Fetch user by either username or email."""
    sql = "SELECT * FROM users WHERE lower(username) = lower(?) OR lower(email) = lower(?) ORDER BY id LIMIT 1"
    return fetch_one(sql, (identifier.strip(), identifier.strip()), db_path=db_path)


# ==========================================
# Employee Model Methods
# ==========================================

def get_employee_by_user_id(user_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    sql = """
    SELECT e.*, u.username, u.email, u.is_active as user_active
    FROM employees e
    JOIN users u ON e.user_id = u.id
    WHERE e.user_id = ?
    """
    return fetch_one(sql, (user_id,), db_path=db_path)


def get_employee_by_id(employee_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    sql = """
    SELECT e.*, u.username, u.email, u.is_active as user_active
    FROM employees e
    JOIN users u ON e.user_id = u.id
    WHERE e.id = ?
    """
    return fetch_one(sql, (employee_id,), db_path=db_path)


def get_all_employees(
    department: Optional[str] = None,
    status: Optional[str] = None,
    search_query: Optional[str] = None,
    db_path: Optional[Path] = None
) -> List[Dict[str, Any]]:
    """Retrieve list of employees with optional filters."""
    sql = """
    SELECT 
        e.*, 
        u.username, 
        u.email, 
        u.is_active as user_active,
        COUNT(c.id) as total_claims,
        COALESCE(SUM(CASE WHEN c.status = 'Approved' THEN c.amount ELSE 0 END), 0) as total_reimbursed,
        COALESCE(SUM(CASE WHEN c.status IN ('Pending', 'Under Review') THEN c.amount ELSE 0 END), 0) as total_pending
    FROM employees e
    JOIN users u ON e.user_id = u.id
    LEFT JOIN expense_claims c ON e.id = c.employee_id
    WHERE 1=1
    """
    params: List[Any] = []

    if department and department != "All":
        sql += " AND e.department = ?"
        params.append(department)

    if status and status != "All":
        sql += " AND e.status = ?"
        params.append(status)

    if search_query:
        query = f"%{search_query.strip()}%"
        sql += " AND (e.full_name LIKE ? OR e.employee_code LIKE ? OR u.email LIKE ?)"
        params.extend([query, query, query])

    sql += " GROUP BY e.id ORDER BY e.created_at DESC"
    return execute_query(sql, tuple(params), db_path=db_path)


def update_employee_details(
    employee_id: int,
    full_name: str,
    department: str,
    designation: str,
    phone: Optional[str],
    db_path: Optional[Path] = None,
    actor_user_id: Optional[int] = None,
) -> bool:
    """Update profile fields. Only an active administrator may call this."""
    require_admin(actor_user_id, db_path=db_path)
    sql = """
    UPDATE employees 
    SET full_name = ?, department = ?, designation = ?, phone = ?, updated_at = CURRENT_TIMESTAMP
    WHERE id = ?
    """
    execute_commit(sql, (full_name, department, designation, phone, employee_id), db_path=db_path)
    return True


def update_employee_budget(
    employee_id: int,
    monthly_budget: float,
    current_balance: float,
    db_path: Optional[Path] = None,
    actor_user_id: Optional[int] = None,
) -> bool:
    """Assign/update an employee budget. Only an active administrator may call this."""
    require_admin(actor_user_id, db_path=db_path)
    if monthly_budget < 0 or current_balance < 0:
        raise ValueError("Budget and balance cannot be negative.")
    sql = """
    UPDATE employees 
    SET monthly_budget = ?, current_balance = ?, updated_at = CURRENT_TIMESTAMP
    WHERE id = ?
    """
    execute_commit(sql, (monthly_budget, current_balance, employee_id), db_path=db_path)
    return True


def toggle_employee_status(
    employee_id: int,
    new_status: str,
    db_path: Optional[Path] = None,
    actor_user_id: Optional[int] = None,
) -> bool:
    """Activates or deactivates an employee and syncs user is_active flag (admin only)."""
    require_admin(actor_user_id, db_path=db_path)
    if new_status not in ("Active", "Inactive"):
        raise ValueError(f"Invalid employee status: {new_status!r}")
    is_active_val = 1 if new_status == "Active" else 0
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE employees SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_status, employee_id)
        )
        cursor.execute(
            """
            UPDATE users 
            SET is_active = ?, updated_at = CURRENT_TIMESTAMP 
            WHERE id = (SELECT user_id FROM employees WHERE id = ?)
            """,
            (is_active_val, employee_id)
        )
    return True


# ==========================================
# Expense Claims Model Methods
# ==========================================

def _discard_rejected_upload(invoice_path: Optional[str]) -> None:
    """Remove the stored file of a document refused as a claim. Rejected files are not retained."""
    if not invoice_path:
        return
    from config import UPLOADS_DIR
    target = UPLOADS_DIR / Path(str(invoice_path).replace("\\", "/")).name
    if target.is_file():
        target.unlink(missing_ok=True)


def generate_claim_reference(db_path: Optional[Path] = None) -> str:
    """Generate sequential reference like CLM-202611-0001."""
    now = datetime.now()
    prefix = f"CLM-{now.strftime('%Y%m')}"
    sql = "SELECT COUNT(*) as count FROM expense_claims WHERE claim_reference LIKE ?"
    result = fetch_one(sql, (f"{prefix}%",), db_path=db_path)
    next_idx = (result["count"] if result else 0) + 1
    return f"{prefix}-{next_idx:04d}"


def create_claim_record(
    employee_id: int,
    category: str,
    amount: float,
    expense_date: date,
    merchant_name: str,
    description: str,
    invoice_path: str,
    invoice_filename: str,
    invoice_file_size: int,
    invoice_mime_type: str,
    currency: str = CURRENCY_CODE,
    invoice_number: Optional[str] = None,
    ocr_status: Optional[str] = "Pending",
    ocr_confidence: Optional[float] = None,
    ocr_raw_text: Optional[str] = None,
    agent_recommendation: Optional[str] = None,
    agent_decision_reasons: Optional[str] = None,
    audit_results_json: Optional[str] = None,
    document_validation_status: Optional[str] = "PENDING",
    extracted_fields_json: Optional[str] = None,
    db_path: Optional[Path] = None
) -> Dict[str, Any]:
    """Insert a new expense claim record with optional OCR, validation, and agent metadata."""
    if ocr_status == "INVALID_DOCUMENT" or document_validation_status in INVALID_DOCUMENT_STATUSES:
        _discard_rejected_upload(invoice_path)
        raise ValueError(INVALID_DOCUMENT_MESSAGE)

    claim_ref = generate_claim_reference(db_path=db_path)

    # Check which columns exist in the active database schema
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(expense_claims)")
        cols = {row[1] for row in cursor.fetchall()}

    has_m4 = "invoice_number" in cols
    has_m5 = "document_validation_status" in cols

    if has_m5:
        sql = """
        INSERT INTO expense_claims (
            claim_reference, employee_id, category, amount, currency, expense_date,
            merchant_name, description, invoice_path, invoice_filename,
            invoice_file_size, invoice_mime_type, status, submitted_at,
            invoice_number, ocr_status, ocr_confidence, ocr_raw_text,
            agent_recommendation, agent_decision_reasons, audit_results_json,
            document_validation_status, extracted_fields_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', CURRENT_TIMESTAMP, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        params = (
            claim_ref,
            employee_id,
            category,
            amount,
            currency,
            str(expense_date),
            merchant_name,
            description,
            invoice_path,
            invoice_filename,
            invoice_file_size,
            invoice_mime_type,
            invoice_number,
            ocr_status,
            ocr_confidence,
            ocr_raw_text,
            agent_recommendation,
            agent_decision_reasons,
            audit_results_json,
            document_validation_status,
            extracted_fields_json,
        )
    elif has_m4:
        sql = """
        INSERT INTO expense_claims (
            claim_reference, employee_id, category, amount, currency, expense_date,
            merchant_name, description, invoice_path, invoice_filename,
            invoice_file_size, invoice_mime_type, status, submitted_at,
            invoice_number, ocr_status, ocr_confidence, ocr_raw_text,
            agent_recommendation, agent_decision_reasons, audit_results_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', CURRENT_TIMESTAMP, ?, ?, ?, ?, ?, ?, ?)
        """
        params = (
            claim_ref,
            employee_id,
            category,
            amount,
            currency,
            str(expense_date),
            merchant_name,
            description,
            invoice_path,
            invoice_filename,
            invoice_file_size,
            invoice_mime_type,
            invoice_number,
            ocr_status,
            ocr_confidence,
            ocr_raw_text,
            agent_recommendation,
            agent_decision_reasons,
            audit_results_json,
        )
    else:
        sql = """
        INSERT INTO expense_claims (
            claim_reference, employee_id, category, amount, currency, expense_date,
            merchant_name, description, invoice_path, invoice_filename,
            invoice_file_size, invoice_mime_type, status, submitted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', CURRENT_TIMESTAMP)
        """
        params = (
            claim_ref,
            employee_id,
            category,
            amount,
            currency,
            str(expense_date),
            merchant_name,
            description,
            invoice_path,
            invoice_filename,
            invoice_file_size,
            invoice_mime_type,
        )

    claim_id = execute_commit(sql, params, db_path=db_path)
    return {
        "id": claim_id,
        "claim_reference": claim_ref,
        "amount": amount,
        "status": "Pending",
        "invoice_number": invoice_number,
    }


def update_claim_audit_results(
    claim_id: int,
    agent_recommendation: str,
    agent_decision_reasons: str,
    audit_results_json: str,
    invoice_number: Optional[str] = None,
    document_validation_status: Optional[str] = None,
    extracted_fields_json: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> bool:
    """Persist DecisionAgent recommendation and verification findings in SQLite."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(expense_claims)")
        cols = {row[1] for row in cursor.fetchall()}
        if "agent_recommendation" not in cols:
            return False

        updates = [
            "agent_recommendation = ?",
            "agent_decision_reasons = ?",
            "audit_results_json = ?",
        ]
        params = [agent_recommendation, agent_decision_reasons, audit_results_json]

        if invoice_number:
            updates.append("invoice_number = COALESCE(invoice_number, ?)")
            params.append(invoice_number)
        if document_validation_status and "document_validation_status" in cols:
            updates.append("document_validation_status = ?")
            params.append(document_validation_status)
        if extracted_fields_json and "extracted_fields_json" in cols:
            updates.append("extracted_fields_json = ?")
            params.append(extracted_fields_json)

        params.append(claim_id)
        sql = f"UPDATE expense_claims SET {', '.join(updates)} WHERE id = ?"
        conn.execute(sql, tuple(params))
        conn.commit()
    return True


def get_claims_by_employee(
    employee_id: int,
    status: Optional[str] = None,
    category: Optional[str] = None,
    db_path: Optional[Path] = None
) -> List[Dict[str, Any]]:
    """Retrieve expense claims for a specific employee."""
    sql = """
    SELECT c.*, u.username as reviewer_username
    FROM expense_claims c
    LEFT JOIN users u ON c.reviewed_by = u.id
    WHERE c.employee_id = ?
    """
    params: List[Any] = [employee_id]

    if status and status != "All":
        sql += " AND c.status = ?"
        params.append(status)

    if category and category != "All":
        sql += " AND c.category = ?"
        params.append(category)

    sql += " ORDER BY c.submitted_at DESC"
    return execute_query(sql, tuple(params), db_path=db_path)


def get_all_claims(
    status: Optional[str] = None,
    category: Optional[str] = None,
    department: Optional[str] = None,
    search_query: Optional[str] = None,
    db_path: Optional[Path] = None
) -> List[Dict[str, Any]]:
    """Retrieve claims across all employees for Admin view."""
    sql = """
    SELECT 
        c.*, 
        e.employee_code, 
        e.full_name as employee_name, 
        e.department,
        e.current_balance,
        e.monthly_budget,
        u.username as reviewer_username
    FROM expense_claims c
    JOIN employees e ON c.employee_id = e.id
    LEFT JOIN users u ON c.reviewed_by = u.id
    WHERE 1=1
    """
    params: List[Any] = []

    if status and status != "All":
        sql += " AND c.status = ?"
        params.append(status)

    if category and category != "All":
        sql += " AND c.category = ?"
        params.append(category)

    if department and department != "All":
        sql += " AND e.department = ?"
        params.append(department)

    if search_query:
        query = f"%{search_query.strip()}%"
        sql += " AND (c.claim_reference LIKE ? OR c.merchant_name LIKE ? OR e.full_name LIKE ? OR e.employee_code LIKE ?)"
        params.extend([query, query, query, query])

    sql += " ORDER BY c.submitted_at DESC"
    return execute_query(sql, tuple(params), db_path=db_path)


def get_claim_by_id(claim_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Get single claim with detailed employee info."""
    sql = """
    SELECT 
        c.*, 
        e.employee_code, 
        e.full_name as employee_name, 
        e.department,
        e.designation,
        e.current_balance,
        e.monthly_budget,
        e.phone as employee_phone,
        u.email as employee_email,
        r.username as reviewer_username
    FROM expense_claims c
    JOIN employees e ON c.employee_id = e.id
    JOIN users u ON e.user_id = u.id
    LEFT JOIN users r ON c.reviewed_by = r.id
    WHERE c.id = ?
    """
    return fetch_one(sql, (claim_id,), db_path=db_path)


def update_claim_status(
    claim_id: int,
    new_status: str,
    admin_user_id: int,
    admin_remarks: str = "",
    db_path: Optional[Path] = None,
    only_if_open: bool = False,
) -> bool:
    """
    Approve / Reject / re-queue a claim and keep the employee balance consistent.

    only_if_open=True (used by the Administrator Decision UI) refuses the update when the
    claim already carries a final decision (Approved/Rejected), checked inside the same
    transaction so a stale or double-submitted form cannot overwrite a final decision.

    Rules (all enforced inside ONE SQLite write transaction):
    - Only an active administrator may change a claim status.
    - Non-Approved -> Approved: deduct the amount; refused if it exceeds the available balance.
    - Approved -> non-Approved: refund the amount exactly once.
    - Approved -> Approved or non-Approved -> non-Approved: no balance change
      (repeated requests never double-deduct or double-refund).
    - The claim row is updated only if its status is still the one read at the start of
      the transaction, so concurrent reviewers cannot apply the same transition twice.
    Returns False if the claim does not exist. Raises AuthorizationError / ClaimUpdateError
    on refusal; in that case nothing is written.
    """
    if new_status not in VALID_CLAIM_STATUSES:
        raise ClaimUpdateError(f"Invalid claim status: {new_status!r}")
    admin_remarks = (admin_remarks or "").strip()
    if len(admin_remarks) > MAX_REMARKS_LENGTH:
        raise ClaimUpdateError(f"Remarks must be at most {MAX_REMARKS_LENGTH} characters.")
    if new_status == "Rejected" and not admin_remarks:
        raise RejectionReasonRequiredError("A rejection reason is required to reject a claim.")

    with get_db_connection(db_path) as conn:
        # Take the write lock up-front so read-check-write is serialized across sessions.
        conn.execute("BEGIN IMMEDIATE")
        require_admin(admin_user_id, conn=conn)

        claim = conn.execute(
            "SELECT id, claim_reference, employee_id, amount, status, merchant_name "
            "FROM expense_claims WHERE id = ?",
            (claim_id,),
        ).fetchone()
        if not claim:
            return False

        employee = conn.execute(
            "SELECT id, current_balance FROM employees WHERE id = ?",
            (claim["employee_id"],),
        ).fetchone()
        if not employee:
            raise ClaimUpdateError("Claim is not linked to a valid employee record.")

        old_status = claim["status"]
        if only_if_open and old_status in FINAL_CLAIM_STATUSES:
            raise ClaimAlreadyFinalizedError(
                f"Claim {claim['claim_reference']} already has a final decision ({old_status})."
            )
        amount = float(claim["amount"])
        employee_id = employee["id"]

        if new_status == "Approved" and old_status != "Approved":
            balance = float(employee["current_balance"])
            if amount > balance + 1e-9:
                raise InsufficientBudgetError(
                    f"Claim amount {amount:,.2f} exceeds the available balance {balance:,.2f}."
                )
            cur = conn.execute(
                """
                UPDATE employees
                SET current_balance = current_balance - ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND current_balance >= ?
                """,
                (amount, employee_id, amount),
            )
            if cur.rowcount != 1:
                raise InsufficientBudgetError("Available balance changed; approval refused.")
        elif old_status == "Approved" and new_status != "Approved":
            conn.execute(
                """
                UPDATE employees
                SET current_balance = current_balance + ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (amount, employee_id),
            )

        cur = conn.execute(
            """
            UPDATE expense_claims
            SET status = ?, admin_remarks = ?, reviewed_by = ?, reviewed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = ? AND employee_id = ?
            """,
            (new_status, admin_remarks, admin_user_id, claim_id, old_status, employee_id),
        )
        if cur.rowcount != 1:
            raise ClaimUpdateError("Claim was modified concurrently; please retry.")

        # Audit log written in the same transaction (a second connection would block on the lock).
        conn.execute(
            "INSERT INTO activity_logs (user_id, action, description) VALUES (?, ?, ?)",
            (
                admin_user_id,
                f"CLAIM_{new_status.upper().replace(' ', '_')}",
                f"Claim {claim['claim_reference']} ({claim['merchant_name']} - {amount:.2f}) "
                f"status changed {old_status} -> {new_status} by Admin",
            ),
        )
    return True


def submit_expense_claim(
    actor_user_id: int,
    requested_employee_id: Optional[int],
    category: str,
    amount: float,
    expense_date: date,
    merchant_name: str,
    description: str,
    invoice_path: str,
    invoice_filename: str,
    invoice_file_size: int,
    invoice_mime_type: str,
    currency: str = CURRENCY_CODE,
    invoice_number: Optional[str] = None,
    ocr_status: Optional[str] = "Pending",
    ocr_confidence: Optional[float] = None,
    ocr_raw_text: Optional[str] = None,
    agent_recommendation: Optional[str] = None,
    agent_decision_reasons: Optional[str] = None,
    audit_results_json: Optional[str] = None,
    document_validation_status: Optional[str] = "PENDING",
    extracted_fields_json: Optional[str] = None,
    db_path: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Authorized claim submission used by the UI.
    The claimant is derived from the authenticated actor in the database:
    only active employees may submit, and only for their own profile.
    Administrators review claims but cannot submit them. Deactivated accounts are refused.
    """
    employee_id = resolve_claimant_employee_id(actor_user_id, requested_employee_id, db_path=db_path)

    # Backend document gate, independent of the UI. It fails closed: a claim needs persisted OCR
    # text that still classifies as a genuine invoice. Stored text is re-checked; OCR is not re-run.
    from modules.common.document_validator import classify_and_validate_document
    evidence = (ocr_raw_text or "").strip()
    verdict = classify_and_validate_document(evidence, ocr_status=ocr_status or "") if evidence else None
    if verdict is None or not verdict.is_valid or document_validation_status != "GENUINE_INVOICE":
        _discard_rejected_upload(invoice_path)
        raise ValueError(INVALID_DOCUMENT_MESSAGE)

    return create_claim_record(
        employee_id=employee_id,
        category=category,
        amount=amount,
        expense_date=expense_date,
        merchant_name=merchant_name,
        description=description,
        invoice_path=invoice_path,
        invoice_filename=invoice_filename,
        invoice_file_size=invoice_file_size,
        invoice_mime_type=invoice_mime_type,
        currency=currency,
        invoice_number=invoice_number,
        ocr_status=ocr_status,
        ocr_confidence=ocr_confidence,
        ocr_raw_text=ocr_raw_text,
        agent_recommendation=agent_recommendation,
        agent_decision_reasons=agent_decision_reasons,
        audit_results_json=audit_results_json,
        document_validation_status=document_validation_status,
        extracted_fields_json=extracted_fields_json,
        db_path=db_path,
    )


def get_authorized_invoice(
    actor_user_id: Optional[int],
    claim_id: int,
    db_path: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Return the invoice reference of a claim if the actor may view it.
    Admins may view any submitted invoice; employees only invoices of their own claims.
    Raises AuthorizationError otherwise (including deactivated / unknown actors).
    """
    actor = get_active_actor(actor_user_id, db_path=db_path)
    claim = fetch_one(
        "SELECT id, employee_id, invoice_path, invoice_filename, invoice_mime_type "
        "FROM expense_claims WHERE id = ?",
        (claim_id,),
        db_path=db_path,
    )
    if not claim:
        raise AuthorizationError("Claim not found.")
    if actor["role"] != "admin" and claim["employee_id"] != actor["employee_id"]:
        raise AuthorizationError("You are not allowed to view this invoice.")
    return claim


# ==========================================
# Metrics & System Activity Methods
# ==========================================

def get_system_stats(db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Calculate aggregate high-level metrics for admin dashboard."""
    stats: Dict[str, Any] = {}

    emp_res = fetch_one("SELECT COUNT(*) as count FROM employees", db_path=db_path)
    stats["total_employees"] = emp_res["count"] if emp_res else 0

    active_emp = fetch_one("SELECT COUNT(*) as count FROM employees WHERE status = 'Active'", db_path=db_path)
    stats["active_employees"] = active_emp["count"] if active_emp else 0

    claims_agg = fetch_one(
        """
        SELECT 
            COUNT(*) as total_claims,
            COALESCE(SUM(amount), 0) as total_amount,
            COALESCE(SUM(CASE WHEN status IN ('Pending', 'Under Review') THEN 1 ELSE 0 END), 0) as pending_claims,
            COALESCE(SUM(CASE WHEN status = 'Approved' THEN 1 ELSE 0 END), 0) as approved_claims,
            COALESCE(SUM(CASE WHEN status = 'Rejected' THEN 1 ELSE 0 END), 0) as rejected_claims,
            COALESCE(SUM(CASE WHEN status = 'Approved' THEN amount ELSE 0 END), 0) as approved_amount,
            COALESCE(SUM(CASE WHEN status IN ('Pending', 'Under Review') THEN amount ELSE 0 END), 0) as pending_amount
        FROM expense_claims
        """,
        db_path=db_path
    )

    if claims_agg:
        stats.update(claims_agg)
    else:
        stats.update({
            "total_claims": 0,
            "total_amount": 0.0,
            "pending_claims": 0,
            "approved_claims": 0,
            "rejected_claims": 0,
            "approved_amount": 0.0,
            "pending_amount": 0.0
        })

    return stats


def get_employee_stats(employee_id: int, db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Calculate aggregate stats for an individual employee dashboard."""
    sql = """
    SELECT 
        COUNT(*) as total_claims,
        COALESCE(SUM(amount), 0) as total_amount,
        COALESCE(SUM(CASE WHEN status IN ('Pending', 'Under Review') THEN 1 ELSE 0 END), 0) as pending_claims,
        COALESCE(SUM(CASE WHEN status = 'Approved' THEN 1 ELSE 0 END), 0) as approved_claims,
        COALESCE(SUM(CASE WHEN status = 'Rejected' THEN 1 ELSE 0 END), 0) as rejected_claims,
        COALESCE(SUM(CASE WHEN status = 'Approved' THEN amount ELSE 0 END), 0) as approved_amount,
        COALESCE(SUM(CASE WHEN status IN ('Pending', 'Under Review') THEN amount ELSE 0 END), 0) as pending_amount
    FROM expense_claims
    WHERE employee_id = ?
    """
    res = fetch_one(sql, (employee_id,), db_path=db_path)
    return res if res else {
        "total_claims": 0,
        "total_amount": 0.0,
        "pending_claims": 0,
        "approved_claims": 0,
        "rejected_claims": 0,
        "approved_amount": 0.0,
        "pending_amount": 0.0
    }


def get_recent_activities(limit: int = 10, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Fetch latest system activity log entries."""
    sql = """
    SELECT a.*, u.username, u.role
    FROM activity_logs a
    LEFT JOIN users u ON a.user_id = u.id
    ORDER BY a.created_at DESC
    LIMIT ?
    """
    return execute_query(sql, (limit,), db_path=db_path)

