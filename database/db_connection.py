"""
Database Connection and Initialization Manager
Manages SQLite connections, schema initialization, and transactional queries.
"""

import secrets
import sqlite3
import string
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, List, Optional, Tuple, Any, Dict
import bcrypt

try:
    import config as _config
    from config import DB_PATH, SCHEMA_PATH, DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD
    from database.migrations import apply_migrations
except ImportError:
    from expense_audit_system import config as _config
    from expense_audit_system.database.migrations import apply_migrations
    from expense_audit_system.config import (
        DB_PATH,
        SCHEMA_PATH,
        DEFAULT_ADMIN_USERNAME,
        DEFAULT_ADMIN_EMAIL,
        DEFAULT_ADMIN_PASSWORD,
    )


@contextmanager
def get_db_connection(db_path: Optional[Path] = None) -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager yielding a thread-safe SQLite connection with foreign keys enabled
    and dictionary-like sqlite3.Row row_factory.
    """
    target_path = db_path or DB_PATH
    # Ensure parent directory exists
    Path(target_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target_path), timeout=20.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute_query(sql: str, params: Optional[Tuple[Any, ...]] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Execute a SELECT query and return list of dictionaries."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params or ())
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def fetch_one(sql: str, params: Optional[Tuple[Any, ...]] = None, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Execute a query and return a single row as dictionary, or None."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params or ())
        row = cursor.fetchone()
        return dict(row) if row else None


def execute_commit(sql: str, params: Optional[Tuple[Any, ...]] = None, db_path: Optional[Path] = None) -> int:
    """Execute an INSERT/UPDATE/DELETE query and return the lastrowid or affected rows."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params or ())
        return cursor.lastrowid


def log_activity(user_id: Optional[int], action: str, description: str, db_path: Optional[Path] = None) -> int:
    """Record an audit trail activity entry."""
    sql = """
    INSERT INTO activity_logs (user_id, action, description)
    VALUES (?, ?, ?)
    """
    try:
        return execute_commit(sql, (user_id, action, description), db_path=db_path)
    except Exception as e:
        print(f"[Warning] Failed to write activity log: {e}")
        return -1


def generate_strong_password(length: int = 16) -> str:
    """Random password that satisfies the application password policy."""
    alphabet = string.ascii_letters + string.digits + "!@#%^&*-_"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in pwd) and any(c.isupper() for c in pwd)
                and any(c.isdigit() for c in pwd) and any(not c.isalnum() for c in pwd)):
            return pwd


def _announce_generated_credential(account: str, password: str) -> None:
    print(
        "\n" + "=" * 70
        + f"\n[AuditFlow AI] Generated initial password for '{account}': {password}"
        + "\nStore it securely and change it after first login (Settings > Security & Password)."
        + "\nSet ADMIN_PASSWORD / DEMO_EMPLOYEE_PASSWORD to choose your own.\n"
        + "=" * 70 + "\n"
    )


def _table_exists(db_path: Path, table: str) -> bool:
    if not Path(db_path).exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone() is not None
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None, seed_sample_data: Optional[bool] = None) -> None:
    """
    Initialize SQLite database from schema.sql, apply versioned migrations and create the
    initial administrator. Seeds sample employee and expense claims on a clean database.
    Existing data is never modified; an existing database is backed up before migrating.
    """
    target_path = Path(db_path or DB_PATH)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if seed_sample_data is None:
        seed_sample_data = _config.SEED_DEMO_DATA

    pre_existing = _table_exists(target_path, "users")

    with get_db_connection(target_path) as conn:
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())

    apply_migrations(target_path, backup_existing=pre_existing)

    existing_admin = fetch_one(
        "SELECT id FROM users WHERE role = 'admin' LIMIT 1",
        db_path=target_path
    )

    if not existing_admin:
        admin_password = _config.DEFAULT_ADMIN_PASSWORD
        if not admin_password:
            admin_password = generate_strong_password()
            _announce_generated_credential(DEFAULT_ADMIN_USERNAME, admin_password)
        admin_hashed = bcrypt.hashpw(admin_password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")

        admin_id = execute_commit(
            """
            INSERT INTO users (username, email, password_hash, role, is_active)
            VALUES (?, ?, ?, 'admin', 1)
            """,
            (DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_EMAIL, admin_hashed),
            db_path=target_path,
        )

        log_activity(
            admin_id,
            "SYSTEM_INIT",
            f"Initialized database and seeded administrator account ({DEFAULT_ADMIN_USERNAME})",
            db_path=target_path
        )

        # Seed sample employee and claims for out-of-the-box evaluation if requested
        if seed_sample_data:
            _seed_demo_data(admin_id, target_path)


# ----------------------------------------------------------------------------
# Demo data
# ----------------------------------------------------------------------------
DEMO_INVOICES = {
    # stored filename: (display filename, vendor, amount)
    "demo_invoice_jetbrains.pdf": ("jetbrains_license_2026.pdf", "JetBrains Inc.", 180.00),
    "demo_invoice_delta.pdf": ("delta_boarding_receipt.pdf", "Delta Airlines", 200.00),
}


def build_sample_invoice_pdf(vendor: str, amount: float) -> bytes:
    """Minimal valid one-page PDF, clearly marked as SAMPLE demo data (not a real invoice)."""
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    lines = [
        "SAMPLE INVOICE - DEMO DATA ONLY",
        f"Vendor: {vendor}",
        f"Amount: INR {amount:,.2f}",
        "Generated by AuditFlow AI for local evaluation.",
    ]
    text_ops = "BT /F1 14 Tf 72 760 Td 18 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    stream = text_ops.encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


def ensure_demo_invoice_files(uploads_dir: Optional[Path] = None) -> List[str]:
    """Create the sample invoice files referenced by demo claims if they are missing.
    Never overwrites an existing file. Returns the filenames created."""
    target_dir = Path(uploads_dir or _config.UPLOADS_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)
    created = []
    for stored, (_display, vendor, amount) in DEMO_INVOICES.items():
        path = target_dir / stored
        if not path.exists():
            path.write_bytes(build_sample_invoice_pdf(vendor, amount))
            created.append(stored)
    return created


def _seed_demo_data(admin_id: int, target_path: Path) -> None:
    """Seed demo employee and initial claims (INR, balance consistent with approved claims)."""
    if fetch_one("SELECT id FROM users WHERE lower(username) = 'john.doe'", db_path=target_path):
        return

    emp_password = _config.DEMO_EMPLOYEE_PASSWORD
    if not emp_password:
        emp_password = generate_strong_password()
        _announce_generated_credential("john.doe", emp_password)
    emp_hashed = bcrypt.hashpw(emp_password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")

    currency = _config.CURRENCY_CODE
    monthly_budget = 3500.00
    approved_demo_amount = DEMO_INVOICES["demo_invoice_jetbrains.pdf"][2]

    user_id = execute_commit(
        "INSERT INTO users (username, email, password_hash, role, is_active) VALUES (?, ?, ?, 'employee', 1)",
        ("john.doe", "john.doe@company.com", emp_hashed),
        db_path=target_path
    )
    emp_id = execute_commit(
        """
        INSERT INTO employees (user_id, employee_code, full_name, department, designation,
                               monthly_budget, current_balance, phone, status)
        VALUES (?, 'EMP-1001', 'John Doe', 'Engineering', 'Senior Software Engineer', ?, ?,
                '+91 98765 43210', 'Active')
        """,
        (user_id, monthly_budget, monthly_budget - approved_demo_amount),
        db_path=target_path
    )
    log_activity(admin_id, "EMPLOYEE_CREATED",
                 "Demo employee EMP-1001 (John Doe) registered for local evaluation", db_path=target_path)

    ensure_demo_invoice_files()
    jb_display, jb_vendor, jb_amount = DEMO_INVOICES["demo_invoice_jetbrains.pdf"]
    dl_display, dl_vendor, dl_amount = DEMO_INVOICES["demo_invoice_delta.pdf"]
    jb_size = len(build_sample_invoice_pdf(jb_vendor, jb_amount))
    dl_size = len(build_sample_invoice_pdf(dl_vendor, dl_amount))

    execute_commit(
        """
        INSERT INTO expense_claims (
            claim_reference, employee_id, category, amount, currency, expense_date,
            merchant_name, description, invoice_path, invoice_filename, invoice_file_size,
            invoice_mime_type, status, admin_remarks, submitted_at, reviewed_at, reviewed_by
        ) VALUES (
            'CLM-2026-0001', ?, 'Software & SaaS Subscriptions', ?, ?, '2026-10-15',
            ?, 'Annual IDE subscription license', 'demo_invoice_jetbrains.pdf',
            ?, ?, 'application/pdf', 'Approved',
            'Pre-approved engineering tooling expense.', '2026-10-15 09:30:00', '2026-10-16 11:00:00', ?
        )
        """,
        (emp_id, jb_amount, currency, jb_vendor, jb_display, jb_size, admin_id),
        db_path=target_path
    )
    execute_commit(
        """
        INSERT INTO expense_claims (
            claim_reference, employee_id, category, amount, currency, expense_date,
            merchant_name, description, invoice_path, invoice_filename, invoice_file_size,
            invoice_mime_type, status, submitted_at
        ) VALUES (
            'CLM-2026-0002', ?, 'Travel & Commute', ?, ?, '2026-11-01',
            ?, 'Flight for client onsite architectural meeting', 'demo_invoice_delta.pdf',
            ?, ?, 'application/pdf', 'Pending', '2026-11-01 14:15:00'
        )
        """,
        (emp_id, dl_amount, currency, dl_vendor, dl_display, dl_size),
        db_path=target_path
    )
