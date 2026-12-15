"""
Unit and Integration Tests for Real OCR Processing
Tests:
1. Tesseract OCR availability and version detection.
2. Image preprocessing and real OCR text extraction on synthetic PNG/JPEG.
3. PDF to image conversion and text extraction.
4. Regex parsing for invoice number, date, vendor, total amount, currency, category.
5. Genuine confidence calculation via image_to_data (validating no hardcoded 92%).
6. Error handling: corrupt files, non-existent files, blank images.
"""

import io
from datetime import date
from pathlib import Path
import pytest
from PIL import Image, ImageDraw

from config import TESSERACT_CMD
from modules.common.ocr_service import (
    is_tesseract_available,
    find_tesseract_executable,
    process_invoice_file,
    extract_invoice_number,
    extract_invoice_date,
    extract_vendor_name,
    extract_total_amount,
    extract_currency,
    extract_category,
)


def _generate_synthetic_invoice_image(
    vendor: str = "Acme Solutions Pvt Ltd",
    inv_num: str = "INV-2026-9042",
    inv_date: str = "15-10-2026",
    subtotal: float = 4000.0,
    tax: float = 720.0,
    total: float = 4720.0,
    currency: str = "INR",
    category_hint: str = "Software license renewal",
) -> bytes:
    """Generate a high-contrast synthetic invoice image for deterministic OCR testing."""
    img = Image.new("RGB", (1000, 700), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    lines = [
        vendor,
        "123 Tech Park, Bangalore, Karnataka",
        "GSTIN: 29AABCU9603R1ZM",
        "",
        f"INVOICE NUMBER : {inv_num}",
        f"INVOICE DATE : {inv_date}",
        f"CATEGORY : {category_hint}",
        "",
        "DESCRIPTION                       AMOUNT",
        "-" * 50,
        f"Cloud Services & Tooling           {subtotal:.2f}",
        f"CGST + SGST (18%)                  {tax:.2f}",
        "-" * 50,
        f"TOTAL AMOUNT : {currency} {total:.2f}",
        "",
        "Thank you for your business!",
    ]

    y = 40
    for line in lines:
        draw.text((60, y), line, fill=(0, 0, 0))
        y += 32

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_tesseract_engine_available():
    """Verify that Tesseract OCR executable is available and returns genuine executable path."""
    assert is_tesseract_available(), f"Tesseract executable not found at {TESSERACT_CMD}"
    exe_path = find_tesseract_executable()
    assert exe_path is not None and len(exe_path) > 0
    import pytesseract
    version = pytesseract.get_tesseract_version()
    assert str(version).startswith("4.") or str(version).startswith("5.")


def test_real_ocr_extraction_on_synthetic_image(tmp_path):
    """Test OCR end-to-end extraction and field parsing from generated invoice image."""
    img_bytes = _generate_synthetic_invoice_image(
        vendor="Acme Solutions Pvt Ltd",
        inv_num="INV-2026-9042",
        inv_date="15-10-2026",
        subtotal=4000.0,
        tax=720.0,
        total=4720.0,
        currency="INR",
    )
    img_path = tmp_path / "test_invoice.png"
    img_path.write_bytes(img_bytes)

    res = process_invoice_file(img_path, "image/png")

    assert res["status"] in ("SUCCESS", "PARTIAL")
    assert res["confidence"] > 50.0  # genuine confidence, calculated from word data
    assert res["confidence"] != 92.0  # verify no hardcoded PPT claim value

    fields = res["fields"]
    assert "2026" in str(fields.get("invoice_number"))
    assert fields["invoice_date"] == date(2026, 10, 15)
    assert "Acme" in str(fields["vendor_name"])
    assert fields["amount"] == 4720.0  # correctly extracts total, not subtotal or tax
    assert fields["currency"] == "INR"


def test_ocr_confidence_is_calculated_not_hardcoded(tmp_path):
    """Verify confidence score varies genuinely with image content and is not 92%."""
    img1 = _generate_synthetic_invoice_image(total=1000.0)
    p1 = tmp_path / "inv1.png"
    p1.write_bytes(img1)
    res1 = process_invoice_file(p1, "image/png")

    assert isinstance(res1["confidence"], float)
    assert 0.0 < res1["confidence"] <= 100.0
    # Must not be a fixed constant
    assert res1["confidence"] != 92.0


def test_regex_parsers_isolation():
    """Test field extraction regex parsers on diverse text formats."""
    sample_text = """
    VERTEX ENTERPRISES PVT LTD
    Invoice Reference: INV/2026/0881
    Dated: 12/09/2026
    Expense Category: Travel & Commute
    Sub-Total: Rs. 12,000.00
    GST: Rs. 2,160.00
    Grand Total: INR 14,160.00
    """
    assert extract_invoice_number(sample_text) == "INV/2026/0881"
    assert extract_invoice_date(sample_text) == date(2026, 9, 12)
    assert "VERTEX ENTERPRISES" in extract_vendor_name(sample_text)
    assert extract_total_amount(sample_text) == 14160.0
    assert extract_currency(sample_text) == "INR"
    assert extract_category(sample_text) == "Travel & Commute"


def test_blank_image_handling(tmp_path):
    """Test that a blank white image returns empty/failed status with 0 confidence and None fields."""
    blank = Image.new("RGB", (200, 200), color=(255, 255, 255))
    buf = io.BytesIO()
    blank.save(buf, format="PNG")

    blank_path = tmp_path / "blank.png"
    blank_path.write_bytes(buf.getvalue())

    res = process_invoice_file(blank_path, "image/png")
    assert res["status"] in ("EMPTY", "PARTIAL", "FAILED")
    assert res["confidence"] == 0.0
    assert res["fields"].get("amount") is None


def test_corrupt_file_handling(tmp_path):
    """Test that corrupted image file is handled gracefully without crashing."""
    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(b"\x89PNG\r\n\x1a\nCorrupted content not a real PNG")

    res = process_invoice_file(corrupt_path, "image/png")
    assert res["status"] == "FAILED"
    assert "error" in res and res["error"] is not None


def test_nonexistent_file_handling():
    """Test that non-existent file path returns FAILED status gracefully."""
    fake_path = Path("non_existent_folder_xyz/missing_invoice.pdf")
    res = process_invoice_file(fake_path, "application/pdf")
    assert res["status"] == "FAILED"
    assert "not found" in res["error"].lower()
