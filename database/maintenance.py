"""
Database Maintenance Tool (controlled data corrections)

Usage (from the expense_audit_system folder):
    python -m database.maintenance --check
        Read-only report. Opens the database in SQLite read-only mode; nothing is written.

    python -m database.maintenance --fix-currency
        Set expense_claims.currency to INR where it differs (e.g. legacy 'USD' demo rows).

    python -m database.maintenance --create-demo-invoices
        Create missing sample PDFs for demo claims (demo_invoice_*.pdf). Never overwrites files.

    python -m database.maintenance --reconcile EMP-1001 [EMP-1002 ...]
        Set the listed employees' balance to  monthly budget - approved claims  (only if that
        value is >= 0). Employees must be named explicitly; nothing is reconciled implicitly.

Every write action first stores a full backup in database/backups/ and records an
activity-log entry (MAINTENANCE_*) with the before/after values. Options: --db PATH,
--uploads PATH.
"""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config as _config  # noqa: E402
from database.migrations import backup_database  # noqa: E402
from database.db_connection import DEMO_INVOICES, build_sample_invoice_pdf  # noqa: E402

TOLERANCE = 0.005


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def check(db_path: Path, uploads_dir: Path) -> Dict[str, Any]:
    """Read-only consistency report."""
    conn = _ro_connect(db_path)
    try:
        currency = [dict(r) for r in conn.execute(
            "SELECT claim_reference, currency FROM expense_claims WHERE currency != ? ORDER BY id",
            (_config.CURRENCY_CODE,),
        )]
        balances = []
        for r in conn.execute(
            """
            SELECT e.employee_code, e.full_name, e.monthly_budget, e.current_balance,
                   COALESCE(SUM(CASE WHEN c.status = 'Approved' THEN c.amount END), 0) AS approved
            FROM employees e LEFT JOIN expense_claims c ON c.employee_id = e.id
            GROUP BY e.id ORDER BY e.id
            """
        ):
            expected = float(r["monthly_budget"]) - float(r["approved"])
            balances.append({
                "employee_code": r["employee_code"],
                "full_name": r["full_name"],
                "monthly_budget": float(r["monthly_budget"]),
                "current_balance": float(r["current_balance"]),
                "approved": float(r["approved"]),
                "expected_balance": expected,
                "reconciled": abs(expected - float(r["current_balance"])) < TOLERANCE,
            })
        claims = [dict(r) for r in conn.execute(
            "SELECT claim_reference, invoice_path FROM expense_claims ORDER BY id"
        )]
        referenced = {c["invoice_path"] for c in claims}
        missing = [c for c in claims if not (Path(uploads_dir) / Path(str(c["invoice_path"])).name).is_file()]
        negative = [b["employee_code"] for b in balances if b["current_balance"] < 0 or b["monthly_budget"] < 0]
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()

    unreferenced = sorted(
        p.name for p in Path(uploads_dir).iterdir()
        if p.is_file() and p.name != ".gitkeep" and p.name not in referenced
    ) if Path(uploads_dir).is_dir() else []

    return {
        "schema_version": version,
        "currency_mismatches": currency,
        "balances": balances,
        "missing_invoice_files": missing,
        "unreferenced_uploads": unreferenced,
        "negative_balances": negative,
    }


def print_report(report: Dict[str, Any]) -> None:
    sym = _config.CURRENCY_CODE + " "  # ASCII-safe for Windows consoles
    print(f"Schema version (PRAGMA user_version): {report['schema_version']}")
    cm = report["currency_mismatches"]
    print(f"\nClaims not in {_config.CURRENCY_CODE}: {len(cm)}")
    for c in cm:
        print(f"  {c['claim_reference']}: {c['currency']}")
    print("\nBalance reconciliation (expected = monthly budget - approved claims):")
    for b in report["balances"]:
        flag = "OK" if b["reconciled"] else "MISMATCH"
        print(f"  {b['employee_code']:<10} budget {sym}{b['monthly_budget']:,.2f}  approved {sym}{b['approved']:,.2f}  "
              f"balance {sym}{b['current_balance']:,.2f}  expected {sym}{b['expected_balance']:,.2f}  [{flag}]")
    mf = report["missing_invoice_files"]
    print(f"\nClaims whose invoice file is missing: {len(mf)}")
    for c in mf:
        print(f"  {c['claim_reference']}: {c['invoice_path']}")
    print(f"\nFiles in uploads/ not referenced by any claim: {len(report['unreferenced_uploads'])}")
    for name in report["unreferenced_uploads"]:
        print(f"  {name}")
    print(f"\nNegative balances/budgets: {report['negative_balances'] or 'none'}")


def _log(conn: sqlite3.Connection, action: str, text: str) -> None:
    conn.execute(
        "INSERT INTO activity_logs (user_id, action, description) VALUES (NULL, ?, ?)", (action, text)
    )


def fix_currency(db_path: Path) -> int:
    backup = backup_database(db_path, "pre-fix-currency")
    conn = sqlite3.connect(str(db_path), timeout=20.0)
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT claim_reference, currency FROM expense_claims WHERE currency != ?", (_config.CURRENCY_CODE,)
        ).fetchall()
        conn.execute("UPDATE expense_claims SET currency = ? WHERE currency != ?",
                     (_config.CURRENCY_CODE, _config.CURRENCY_CODE))
        if rows:
            _log(conn, "MAINTENANCE_CURRENCY",
                 "Currency set to " + _config.CURRENCY_CODE + " for " + ", ".join(f"{r[0]} (was {r[1]})" for r in rows))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    print(f"Backup: {backup}\nUpdated {len(rows)} claim(s).")
    return len(rows)


def create_demo_invoices(db_path: Path, uploads_dir: Path) -> List[str]:
    """Create missing demo PDFs that a claim references. Files only; the DB is not changed."""
    conn = _ro_connect(db_path)
    try:
        referenced = {r[0] for r in conn.execute("SELECT invoice_path FROM expense_claims")}
    finally:
        conn.close()
    Path(uploads_dir).mkdir(parents=True, exist_ok=True)
    created = []
    for stored, (_display, vendor, amount) in DEMO_INVOICES.items():
        target = Path(uploads_dir) / stored
        if stored in referenced and not target.exists():
            target.write_bytes(build_sample_invoice_pdf(vendor, amount))
            created.append(stored)
    print(f"Created {len(created)} sample file(s): {created or '-'}")
    return created


def reconcile(db_path: Path, employee_codes: List[str]) -> List[Dict[str, Any]]:
    if not employee_codes:
        raise ValueError("Name the employees to reconcile explicitly (e.g. --reconcile EMP-1001).")
    backup = backup_database(db_path, "pre-reconcile")
    changes = []
    conn = sqlite3.connect(str(db_path), timeout=20.0)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for code in employee_codes:
            row = conn.execute(
                """
                SELECT e.id, e.monthly_budget, e.current_balance,
                       COALESCE((SELECT SUM(amount) FROM expense_claims
                                 WHERE employee_id = e.id AND status = 'Approved'), 0)
                FROM employees e WHERE e.employee_code = ?
                """, (code,)
            ).fetchone()
            if not row:
                raise ValueError(f"Unknown employee code {code!r}")
            emp_id, budget, balance, approved = row
            expected = round(float(budget) - float(approved), 2)
            if expected < 0:
                raise ValueError(f"{code}: approved claims exceed the budget; correct it manually.")
            if abs(expected - float(balance)) < TOLERANCE:
                continue
            conn.execute("UPDATE employees SET current_balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                         (expected, emp_id))
            _log(conn, "MAINTENANCE_RECONCILE",
                 f"{code}: balance {float(balance):.2f} -> {expected:.2f} "
                 f"(budget {float(budget):.2f} - approved {float(approved):.2f})")
            changes.append({"employee_code": code, "old": float(balance), "new": expected})
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    print(f"Backup: {backup}")
    for c in changes:
        print(f"  {c['employee_code']}: {c['old']:,.2f} -> {c['new']:,.2f}")
    if not changes:
        print("  No change needed.")
    return changes


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Expense audit DB maintenance (backed-up, explicit corrections)")
    parser.add_argument("--db", type=Path, default=_config.DB_PATH)
    parser.add_argument("--uploads", type=Path, default=_config.UPLOADS_DIR)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--fix-currency", action="store_true")
    group.add_argument("--create-demo-invoices", action="store_true")
    group.add_argument("--reconcile", nargs="+", metavar="EMP_CODE")
    args = parser.parse_args(argv)

    if not Path(args.db).is_file():
        print(f"Database not found: {args.db}")
        return 2
    if args.check:
        print_report(check(args.db, args.uploads))
    elif args.fix_currency:
        fix_currency(args.db)
    elif args.create_demo_invoices:
        create_demo_invoices(args.db, args.uploads)
    else:
        reconcile(args.db, args.reconcile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
