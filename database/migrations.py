"""
Schema Migrations
Versioned, additive, idempotent schema changes tracked with SQLite's PRAGMA user_version.

Safety rules:
- Migrations never drop, rewrite or delete existing data.
- Before an existing database is migrated, a full copy is written to database/backups/
  (SQLite online-backup API) so the previous state can always be restored.
- A migration whose precondition fails (e.g. existing case-insensitive duplicate usernames)
  is skipped with a warning instead of breaking application startup.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Tuple


def _m1_login_attempts(conn: sqlite3.Connection) -> None:
    """Failed-login tracking for lockout / rate limiting."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            attempt_key TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            window_start TEXT,
            locked_until TEXT
        )
        """
    )


def _m2_non_negative_balance(conn: sqlite3.Connection) -> None:
    """Database-level guard: employee balances and budgets can never become negative."""
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_employees_balance_non_negative_upd
        BEFORE UPDATE OF current_balance, monthly_budget ON employees
        WHEN NEW.current_balance < 0 OR NEW.monthly_budget < 0
        BEGIN
            SELECT RAISE(ABORT, 'Employee balance/budget cannot be negative');
        END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_employees_balance_non_negative_ins
        BEFORE INSERT ON employees
        WHEN NEW.current_balance < 0 OR NEW.monthly_budget < 0
        BEGIN
            SELECT RAISE(ABORT, 'Employee balance/budget cannot be negative');
        END
        """
    )


def _m3_case_insensitive_identity(conn: sqlite3.Connection) -> None:
    """Case-insensitive uniqueness for usernames and emails (skipped if duplicates already exist)."""
    for column in ("username", "email"):
        dup = conn.execute(
            f"SELECT lower({column}) FROM users GROUP BY lower({column}) HAVING COUNT(*) > 1 LIMIT 1"
        ).fetchone()
        if dup:
            print(f"[Migration warning] users.{column} has case-insensitive duplicates; "
                  f"NOCASE unique index not created. Resolve duplicates manually.")
            continue
        conn.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS ux_users_{column}_nocase ON users({column} COLLATE NOCASE)"
        )


def _m4_ocr_and_agent_results(conn: sqlite3.Connection) -> None:
    """Store OCR extraction details and structured decision agent results."""
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(expense_claims)")
    existing_cols = {row[1] for row in cursor.fetchall()}

    new_columns = [
        ("invoice_number", "TEXT"),
        ("ocr_status", "TEXT DEFAULT 'Pending'"),
        ("ocr_confidence", "REAL"),
        ("ocr_raw_text", "TEXT"),
        ("agent_recommendation", "TEXT"),
        ("agent_decision_reasons", "TEXT"),
        ("audit_results_json", "TEXT"),
    ]
    for col_name, col_type in new_columns:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE expense_claims ADD COLUMN {col_name} {col_type}")

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_claims_inv_number ON expense_claims(invoice_number)"
    )




def _m5_document_validation_and_traceability(conn: sqlite3.Connection) -> None:
    """Store document classification status and field-level extraction vs correction traceability."""
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(expense_claims)")
    existing_cols = {row[1] for row in cursor.fetchall()}

    new_columns = [
        ("document_validation_status", "TEXT DEFAULT 'PENDING'"),
        ("extracted_fields_json", "TEXT"),
    ]
    for col_name, col_type in new_columns:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE expense_claims ADD COLUMN {col_name} {col_type}")


def _m6_block_invalid_document_claims(conn: sqlite3.Connection) -> None:
    """Database-level guard: a document classified as invalid can never become a claim row."""
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_claims_reject_invalid_documents
        BEFORE INSERT ON expense_claims
        WHEN NEW.ocr_status = 'INVALID_DOCUMENT'
          OR NEW.document_validation_status IN ('IDENTITY_DOCUMENT', 'NON_INVOICE')
        BEGIN
            SELECT RAISE(ABORT, 'Invalid document: only genuine invoices can become claims');
        END
        """
    )


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "login_attempts table", _m1_login_attempts),
    (2, "non-negative balance triggers", _m2_non_negative_balance),
    (3, "case-insensitive username/email uniqueness", _m3_case_insensitive_identity),
    (4, "ocr and decision agent persistence", _m4_ocr_and_agent_results),
    (5, "document validation and field traceability", _m5_document_validation_and_traceability),
    (6, "block invalid document claims", _m6_block_invalid_document_claims),
]
LATEST_VERSION = MIGRATIONS[-1][0]


def get_schema_version(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def backup_database(db_path: Path, label: str) -> Path:
    """Write a consistent copy of the database to <db dir>/backups/ and return its path."""
    backup_dir = Path(db_path).parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = backup_dir / f"{Path(db_path).stem}.{label}.{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def apply_migrations(db_path: Path, backup_existing: bool = True) -> List[int]:
    """Apply pending migrations in order. Returns the list of versions applied."""
    current = get_schema_version(db_path)
    pending = [m for m in MIGRATIONS if m[0] > current]
    if not pending:
        return []
    if backup_existing:
        backup_database(db_path, f"pre-migration-v{current}")

    applied = []
    conn = sqlite3.connect(str(db_path), timeout=20.0)
    try:
        for version, _name, func in pending:
            conn.execute("BEGIN IMMEDIATE")
            try:
                func(conn)
                conn.execute(f"PRAGMA user_version = {int(version)}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            applied.append(version)
    finally:
        conn.close()
    return applied
