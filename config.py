"""
AuditFlow AI - System Configuration
Intelligent Employee Expense Reimbursement Audit System (Phase 1)
"""

import os
from pathlib import Path

# Base Paths
PROJECT_ROOT = Path(__file__).resolve().parent
DATABASE_DIR = PROJECT_ROOT / "database"
# EXPENSE_AUDIT_UPLOADS_DIR / EXPENSE_AUDIT_DB_PATH run the app against isolated storage
# (browser tests use them so the real database and uploads are never touched).
UPLOADS_DIR = Path(os.getenv("EXPENSE_AUDIT_UPLOADS_DIR") or PROJECT_ROOT / "uploads")
ASSETS_DIR = PROJECT_ROOT / "assets"
TESTS_DIR = PROJECT_ROOT / "tests"

# Database Configuration
DB_NAME = "expense_audit.db"
DB_PATH = Path(os.getenv("EXPENSE_AUDIT_DB_PATH") or DATABASE_DIR / DB_NAME)
SCHEMA_PATH = DATABASE_DIR / "schema.sql"

# Uploads Configuration
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "pdf"}
ALLOWED_MIME_TYPES = {
    "image/jpeg": [".jpg", ".jpeg"],
    "image/png": [".png"],
    "application/pdf": [".pdf"],
}
MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
# Images larger than this pixel count are rejected (decompression-bomb protection)
MAX_INVOICE_IMAGE_PIXELS = 40_000_000
# Unsubmitted uploads older than this are removed by the startup cleanup
ORPHAN_UPLOAD_MAX_AGE_HOURS = 24

# Initial Administrator Account (only used when the database has no administrator yet)
# Passwords are never hardcoded: set ADMIN_PASSWORD in the environment. If it is not set,
# a random strong password is generated once and printed to the server console.
DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@expenseaudit.local")
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")  # None -> generated at first start

# Demo data (sample employee + sample claims) for a fresh local database
SEED_DEMO_DATA = os.getenv("SEED_DEMO_DATA", "1").strip().lower() not in ("0", "false", "no")
DEMO_EMPLOYEE_PASSWORD = os.getenv("DEMO_EMPLOYEE_PASSWORD")  # None -> generated at first start

# Authentication Security Policy
PASSWORD_MIN_LENGTH = 8
MAX_FAILED_LOGIN_ATTEMPTS = 5      # failures allowed inside the window before lockout
LOGIN_ATTEMPT_WINDOW_MINUTES = 15
LOCKOUT_MINUTES = 15

# Employee Budget Policy & Audit Rules Configuration
# Default monthly budget assigned to newly registered employees (existing budgets remain unchanged).
DEFAULT_EMPLOYEE_MONTHLY_BUDGET = 2000.0

# Permitted claim validity window (in days). Invoices older than this are rejected.
CLAIM_VALIDITY_DAYS = 90

# High-value claim threshold (in currency units). Claims exceeding this are routed to Manual Review.
MANUAL_REVIEW_THRESHOLD = 25000.0

# OCR Word Confidence Threshold (0.0 - 100.0). Average confidence below this routes to Manual Review.
MIN_OCR_CONFIDENCE_THRESHOLD = 60.0

# Upper bound for one Tesseract pass, so a pathological image cannot hang the upload screen.
OCR_TIMEOUT_SECONDS = 60

# OCR Executable & Library Paths (auto-detected if present; configurable via environment variables)
TESSERACT_CMD = os.getenv("TESSERACT_CMD", r"C:\Users\ACER\AppData\Local\Tesseract-OCR\tesseract.exe")
POPPLER_PATH = os.getenv("POPPLER_PATH", r"C:\Users\ACER\AppData\Local\poppler\poppler-26.09.0\Library\bin")

# Application Details
APP_NAME = "AuditFlow AI"
APP_SUBTITLE = "Intelligent Employee Expense Reimbursement Audit System"
APP_VERSION = "1.0.0 (Phase 1 Foundation)"
APP_ICON = "💳"

# Domain Options
DEPARTMENTS = [
    "Engineering",
    "Finance & Accounting",
    "Human Resources",
    "Marketing & Growth",
    "Sales & BD",
    "Operations",
    "Legal & Compliance",
    "Product & Design",
]

EXPENSE_CATEGORIES = [
    "Travel & Commute",
    "Meals & Client Entertainment",
    "Office Supplies & Hardware",
    "Software & SaaS Subscriptions",
    "Lodging & Hotel Stay",
    "Training & Professional Development",
    "Telecom & Internet",
    "Medical & Wellness",
    "Miscellaneous",
]

CLAIM_STATUSES = ["Pending", "Approved", "Rejected", "Under Review"]
EMPLOYEE_STATUSES = ["Active", "Inactive"]

# Currency
CURRENCY_CODE = "INR"
CURRENCY_SYMBOL = "₹"
SUPPORTED_CURRENCIES = ["INR", "USD", "EUR", "GBP"]

# Ensure required directories exist
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_DIR.mkdir(parents=True, exist_ok=True)
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

