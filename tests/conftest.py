"""
Pytest Fixtures for Intelligent Expense Audit System Test Suite
Provides temporary isolated database paths and mock files for testing.
"""

import os
import sys
import tempfile
from pathlib import Path
import pytest

# Test-only credentials for seeded accounts in temporary databases (config reads them at import).
os.environ["ADMIN_PASSWORD"] = "Admin@Audit2026!"
os.environ["DEMO_EMPLOYEE_PASSWORD"] = "Employee@2026!"

# Ensure parent package is in path
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from database.db_connection import init_db


@pytest.fixture
def temp_db():
    """Create a temporary clean SQLite database initialized with schema and seed admin."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        temp_path = Path(f.name)

    init_db(db_path=temp_path, seed_sample_data=False)
    yield temp_path

    # Teardown
    try:
        temp_path.unlink(missing_ok=True)
    except Exception:
        pass


@pytest.fixture
def temp_uploads_dir(tmp_path):
    """Temporary upload directory for testing file persistence."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir



# ---------------------------------------------------------------------------
# Regression-test helpers (added for security/budget fixes). The full Streamlit
# app is driven with AppTest against an isolated temp DB and temp uploads dir;
# the real database/expense_audit.db and uploads/ are never touched.
# ---------------------------------------------------------------------------
import functools
import io as _io
from datetime import date
from types import SimpleNamespace as _NS

import config as _config
import database.db_connection as _dbc
import modules.invoice_upload as _iu
import authentication.login as _login

APP_FILE = PACKAGE_ROOT / "app.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SEED_ADMIN = ("admin", "Admin@Audit2026!")
SEED_EMPLOYEE = ("john.doe", "Employee@2026!")


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """Temp DB (seeded exactly like a fresh install) + temp uploads, patched into the app."""
    db = tmp_path / "app_test.db"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    real_db = _config.DB_PATH
    monkeypatch.setattr(_dbc, "DB_PATH", db)
    monkeypatch.setattr(_config, "DB_PATH", db)
    for mod in (_iu, _login, _config):
        monkeypatch.setattr(mod, "UPLOADS_DIR", uploads)
    assert db != real_db
    init_db(db_path=db, seed_sample_data=True)
    return _NS(db=db, uploads=uploads)


def new_app():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(APP_FILE), default_timeout=60)


def by_label(elements, label):
    found = [e for e in elements if e.label == label]
    assert found, f"widget {label!r} not found; available: {[e.label for e in elements]}"
    return found[0]


def page_text(at):
    return "\n".join(str(m.value) for m in list(at.markdown) + list(at.caption))


def ui_login(at, identifier, password, role):
    at.run()
    by_label(at.text_input, "Work Email or Username").input(identifier)
    by_label(at.text_input, "Password").input(password)
    by_label(at.radio, "Select Account Role").set_value(role)
    by_label(at.button, "Sign In →").click()
    at.run()
    return at


def ui_nav(at, label_part):
    radio = at.radio(key="sidebar_nav_radio")
    radio.set_value([o for o in radio.options if label_part in o][0])
    at.run()
    return at


def ui_logout(at):
    by_label(at.button, "Sign Out").click()
    at.run()
    return at


def document_image(lines, fmt="PNG"):
    """Render text lines as a readable document image, so uploads pass through real Tesseract."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.load_default(size=30)
    img = Image.new("RGB", (1400, 90 + 50 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for index, line in enumerate(lines):
        draw.text((60, 45 + 50 * index), line, fill="black", font=font)
    buf = _io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def invoice_lines(invoice_date=None):
    """A genuine-looking invoice dated today, so workflow tests are inside the 90-day window."""
    return [
        "Northwind Traders Pvt Ltd",
        "12 Market Road, Chennai - 600001",
        "GSTIN: 33AABCN1234F1Z5",
        "TAX INVOICE",
        "Invoice No: NW-2041",
        f"Invoice Date: {(invoice_date or date.today()).strftime('%d-%m-%Y')}",
        "Printer toner cartridge   Qty 1   1,000.00",
        "CGST 90.00   SGST 90.00",
        "Grand Total: Rs. 1,180.00",
    ]


@functools.lru_cache(maxsize=None)
def png_bytes(fmt="PNG"):
    return document_image(invoice_lines(), fmt)


@functools.lru_cache(maxsize=None)
def pdf_bytes():
    return document_image(invoice_lines(), "PDF")


def goto(at, page_key):
    """Open a page by its internal key (used for hidden workflow routes such as 'Extracted Details')."""
    at.session_state["current_page"] = page_key
    at.run()
    return at


def ui_fill_invoice(at, vendor="Test Vendor", amount=250.0, number="INV-TEST-001"):
    """Override the OCR-filled fields on the Invoice Details page with test values."""
    by_label(at.text_input, "Invoice Number *").input(number)
    by_label(at.text_input, "Vendor Name *").input(vendor)
    by_label(at.number_input, "Claim Amount (\u20b9) *").set_value(amount)
    return at


def ui_upload(at, name="receipt.png", data=None, mime="image/png"):
    by_label(at.file_uploader, "Upload Invoice (JPG, PNG or PDF)").set_value((name, data or png_bytes(), mime))
    at.run()
    by_label(at.button, "Start Audit").click()
    at.run()
    return at
