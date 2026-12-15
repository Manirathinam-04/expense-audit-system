"""
Real browser verification of the Employee -> SQLite -> Admin workflow.

Starts `streamlit run app.py` as a separate server and drives it with Chrome through Playwright:
real HTTP, real file uploads, real Tesseract. The server runs on its own port against a throwaway
database and uploads folder (EXPENSE_AUDIT_DB_PATH / EXPENSE_AUDIT_UPLOADS_DIR).

Screenshots are written to the folder named by E2E_SCREENSHOT_DIR, or to pytest's temp folder.
"""

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

import pytest

playwright_api = pytest.importorskip("playwright.sync_api", reason="pip install -r requirements.txt")
expect = playwright_api.expect

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ADMIN = ("admin", "Admin@Audit2026!")
EMPLOYEE = ("john.doe", "Employee@2026!")
OCR_TIMEOUT_MS = 60_000


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("e2e")
    db, uploads = root / "e2e.db", root / "uploads"
    uploads.mkdir()
    port = _free_port()
    env = {
        **os.environ,
        "EXPENSE_AUDIT_DB_PATH": str(db),
        "EXPENSE_AUDIT_UPLOADS_DIR": str(uploads),
        "ADMIN_PASSWORD": ADMIN[1],
        "DEMO_EMPLOYEE_PASSWORD": EMPLOYEE[1],
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true",
         "--server.port", str(port), "--server.address", "127.0.0.1",
         "--browser.gatherUsageStats", "false", "--server.fileWatcherType", "none"],
        cwd=PROJECT_ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                if urllib.request.urlopen(f"{url}/_stcore/health", timeout=1).status == 200:
                    break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.fail("Streamlit server did not start")
        yield type("Server", (), {"url": url, "db": db, "uploads": uploads})
    finally:
        process.terminate()
        process.wait(timeout=15)


@pytest.fixture(scope="module")
def chrome():
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(chrome):
    context = chrome.new_context(viewport={"width": 1440, "height": 1100})
    tab = context.new_page()
    tab.set_default_timeout(30_000)
    yield tab
    context.close()


@pytest.fixture(scope="module")
def shots(tmp_path_factory):
    folder = Path(os.getenv("E2E_SCREENSHOT_DIR") or tmp_path_factory.mktemp("shots"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _query(db, sql, params=()):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def _claim_count(db):
    return _query(db, "SELECT COUNT(*) n FROM expense_claims")[0]["n"]


def _login(page, url, credentials, role):
    page.goto(url)
    page.get_by_role("textbox", name="Work Email or Username").fill(credentials[0])
    page.get_by_role("textbox", name="Password", exact=True).fill(credentials[1])
    page.locator('[data-testid="stRadio"]').get_by_text(role, exact=True).click()
    page.get_by_role("button", name="Sign In").click()
    expect(page.get_by_role("button", name="Sign Out")).to_be_visible()


def _open_page(page, label):
    page.locator('[data-testid="stSidebar"]').get_by_text(label).click()


def _upload(page, path):
    _open_page(page, "Upload Invoice")
    start_audit = page.get_by_role("button", name="Start Audit")
    expect(start_audit).to_be_visible()
    uploader = page.locator('[data-testid="stFileUploader"]')
    uploader.locator('input[type="file"]').set_input_files(str(path))
    expect(uploader.locator('[data-testid*="File"]').filter(has_text=re.compile(r"\d+(\.\d+)?\s?[KM]?B")).first).to_be_visible()
    # Uploading reruns the script; wait for the preview that rerun adds before clicking
    if path.suffix != ".pdf":
        expect(page.get_by_text("Preview invoice")).to_be_visible()
    start_audit.click()


def _selected_option(page, label):
    return page.locator('[data-testid="stSelectbox"]').filter(has_text=label).locator("input")


@pytest.mark.parametrize("fixture_name, expected", [
    ("hostel_id_card_redacted.jpg", "Invalid document"),
    ("browser_payment_screenshot_redacted.png", "Browser screenshot"),
    ("browser_checkout_screenshot_redacted.png", "Browser screenshot"),
])
def test_invalid_documents_are_blocked_in_the_browser(server, page, shots, fixture_name, expected):
    _login(page, server.url, EMPLOYEE, "Employee")
    before = _claim_count(server.db)
    files_before = sorted(p.name for p in server.uploads.iterdir())

    _upload(page, FIXTURES / fixture_name)

    alert = page.locator('[data-testid="stAlert"]').filter(has_text=expected)
    expect(alert).to_be_visible(timeout=OCR_TIMEOUT_MS)
    page.screenshot(path=str(shots / f"blocked_{Path(fixture_name).stem}.png"), full_page=True)

    expect(page.get_by_role("textbox", name="Invoice Number")).to_have_count(0)
    expect(page.get_by_role("button", name="Run Audit")).to_have_count(0)
    assert _claim_count(server.db) == before
    assert sorted(p.name for p in server.uploads.iterdir()) == files_before


def test_invoice_from_employee_upload_to_admin_rejection(server, page, chrome, shots):
    # Leave expiry as the only possible reason to reject this 22,833.45 invoice
    page.goto(server.url)
    expect(page.get_by_role("textbox", name="Work Email or Username")).to_be_visible()
    conn = sqlite3.connect(server.db)
    conn.execute("UPDATE employees SET monthly_budget = 100000, current_balance = 100000 WHERE id = 1")
    conn.commit()
    conn.close()
    before = _claim_count(server.db)

    # ---- Employee: upload, OCR-filled form, submit ----
    _login(page, server.url, EMPLOYEE, "Employee")
    _upload(page, FIXTURES / "gst_tax_invoice_2017.png")

    invoice_number = page.get_by_role("textbox", name="Invoice Number")
    expect(invoice_number).to_have_value("3", timeout=OCR_TIMEOUT_MS)
    expect(page.get_by_role("textbox", name="Vendor Name")).to_have_value("ABC Hardware & Co.")
    expect(page.locator('[data-testid="stDateInput"] input')).to_have_value("2017-07-01")
    expect(page.get_by_role("spinbutton", name="Claim Amount")).to_have_value("22833.45")
    expect(_selected_option(page, "Expense Category")).to_have_value("Office Supplies & Hardware")
    expect(_selected_option(page, "Currency")).to_have_value("INR")
    page.screenshot(path=str(shots / "employee_ocr_filled_form.png"), full_page=True)

    page.get_by_role("button", name="Run Audit").click()
    expect(page.get_by_text("Automated Audit Recommendation")).to_be_visible(timeout=OCR_TIMEOUT_MS)

    # ---- SQLite: exactly one new record, carrying the OCR evidence ----
    assert _claim_count(server.db) == before + 1
    claim = _query(server.db, "SELECT * FROM expense_claims ORDER BY id DESC LIMIT 1")[0]
    assert claim["expense_date"] == "2017-07-01"
    assert claim["amount"] == 22833.45
    assert claim["merchant_name"] == "ABC Hardware & Co."
    assert claim["invoice_number"] == "3"
    assert claim["currency"] == "INR"
    assert claim["ocr_status"] == "SUCCESS"
    assert claim["document_validation_status"] == "GENUINE_INVOICE"
    assert claim["ocr_confidence"] >= 60
    evidence = json.loads(claim["extracted_fields_json"])
    assert evidence["ocr_extracted"]["amount"] == 22833.45
    assert evidence["field_evidence"]["amount"]["confidence"] > 0

    page.get_by_role("button", name="Sign Out").click()

    # ---- Admin: same persisted evidence, Reject for exceeding 90 days ----
    admin_context = chrome.new_context(viewport={"width": 1440, "height": 1100})
    admin = admin_context.new_page()
    admin.set_default_timeout(30_000)
    _login(admin, server.url, ADMIN, "Admin")
    _open_page(admin, "Audit Review Queue")

    age = (date.today() - date(2017, 7, 1)).days
    expect(admin.get_by_text(re.compile(rf"{age} days old")).first).to_be_visible()
    expect(admin.locator(".final-rec-value")).to_have_text("Reject")
    table = admin.locator("table").filter(has_text="Original OCR Extracted")
    expect(table).to_contain_text("ABC Hardware & Co.")
    expect(table).to_contain_text("2017-07-01")
    expect(table).to_contain_text("₹ 22,833.45")
    expect(table).to_contain_text("Extracted via OCR")
    expect(admin.get_by_text(f"{claim['ocr_confidence']:.1f}%").first).to_be_visible()
    expect(admin.get_by_text("Tesseract 4").or_(admin.get_by_text("Tesseract 5")).first).to_be_visible()
    admin.screenshot(path=str(shots / "admin_review_evidence.png"), full_page=True)

    reviewed = _query(server.db, "SELECT * FROM expense_claims WHERE id = ?", (claim["id"],))[0]
    assert reviewed["agent_recommendation"] == "Reject"
    assert reviewed["agent_decision_reasons"].count("exceeding the permitted 90-day") == 1
    assert "budget" not in reviewed["agent_decision_reasons"].lower()
    # Review changed nothing OCR produced
    for column in ("ocr_raw_text", "ocr_confidence", "extracted_fields_json", "ocr_status"):
        assert reviewed[column] == claim[column]

    # ---- Admin decision still works ----
    admin.get_by_role("textbox", name="Decision remarks").fill("Invoice is older than 90 days")
    admin.get_by_role("button", name="Reject").click()
    expect(admin.get_by_text("Administrator Final Decision")).to_be_visible()
    admin.screenshot(path=str(shots / "admin_final_decision.png"), full_page=True)
    admin_context.close()

    decided = _query(server.db, "SELECT status, admin_remarks FROM expense_claims WHERE id = ?", (claim["id"],))[0]
    assert decided == {"status": "Rejected", "admin_remarks": "Invoice is older than 90 days"}
    balance = _query(server.db, "SELECT current_balance b FROM employees WHERE id = 1")[0]["b"]
    assert balance == 100000  # a rejected claim deducts nothing
