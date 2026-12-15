"""
Real OCR Processing Service
Integrates Tesseract OCR (via pytesseract), pdf2image with Poppler, Pillow image preprocessing,
and regex-based parsing to extract structured invoice data from receipts and tax invoices.

Supported Formats: JPG, JPEG, PNG, PDF.
Extracted Fields:
- Invoice Number
- Invoice Date
- Vendor / Merchant Name
- Expense Category
- Grand Total
- Currency

A field that cannot be read from the document is returned as None. Nothing here substitutes
today's date, a default category or a default currency: the employee must supply it.
"""

import os
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

from config import (
    EXPENSE_CATEGORIES,
    MIN_OCR_CONFIDENCE_THRESHOLD,
    OCR_TIMEOUT_SECONDS,
    TESSERACT_CMD,
    POPPLER_PATH,
)
from modules.common.document_validator import (
    classify_and_validate_document,
    sanitize_ocr_text_for_storage,
    DocumentCategory,
)

# A missing OCR package must surface as an explicit UNAVAILABLE result that blocks the upload,
# never as an import error that a caller could swallow and treat as "document is fine".
try:
    import pytesseract
    HAS_PYTESSERACT = True
except ImportError:
    pytesseract = None
    HAS_PYTESSERACT = False

# Optional PDF fallbacks
try:
    import pdf2image
    HAS_PDF2IMAGE = True
except ImportError:
    HAS_PDF2IMAGE = False

try:
    import pypdf
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False


def find_tesseract_executable() -> Optional[str]:
    """Auto-detect Tesseract OCR binary across environment and common paths."""
    candidates = [
        os.getenv("TESSERACT_CMD"),
        TESSERACT_CMD,
        r"C:\Users\ACER\AppData\Local\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        shutil.which("tesseract"),
        shutil.which("tesseract.exe"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(Path(c).resolve())
    return None


def find_poppler_bin() -> Optional[str]:
    """Auto-detect Poppler library directory containing pdftoppm."""
    candidates = [
        os.getenv("POPPLER_PATH"),
        POPPLER_PATH,
        r"C:\Users\ACER\AppData\Local\poppler\poppler-26.09.0\Library\bin",
        r"C:\Program Files\poppler\bin",
        r"C:\Program Files (x86)\poppler\bin",
    ]
    for c in candidates:
        if c and Path(c).is_dir():
            if (Path(c) / "pdftoppm.exe").exists() or (Path(c) / "pdftoppm").exists():
                return str(Path(c).resolve())
    which_pdf = shutil.which("pdftoppm")
    if which_pdf:
        return str(Path(which_pdf).parent.resolve())
    return None


# Configure Tesseract path if found
_TESS_PATH = find_tesseract_executable()
if _TESS_PATH and HAS_PYTESSERACT:
    pytesseract.pytesseract.tesseract_cmd = _TESS_PATH


def is_tesseract_available() -> bool:
    """Verify if Tesseract is installed, configured, and responsive."""
    tess_path = find_tesseract_executable()
    if not tess_path or not HAS_PYTESSERACT:
        return False
    pytesseract.pytesseract.tesseract_cmd = tess_path
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def preprocess_image(img: Image.Image) -> Image.Image:
    """Preprocess image with grayscale conversion, contrast enhancement, and scaling for OCR."""
    # 1. Correct EXIF orientation
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass

    # 2. Convert to RGB then Grayscale
    if img.mode != "RGB":
        img = img.convert("RGB")
    gray = img.convert("L")

    # 3. Upscale small images for clearer character recognition
    w, h = gray.size
    if w < 1200:
        scale = max(1.5, 1200.0 / w)
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    # 4. Enhance contrast
    enhancer = ImageEnhance.Contrast(gray)
    enhanced = enhancer.enhance(1.8)

    # 5. Clean sharpen
    enhancer_sharp = ImageEnhance.Sharpness(enhanced)
    return enhancer_sharp.enhance(1.5)


def _long_thin_runs(dark: np.ndarray) -> np.ndarray:
    """Mark long, thin horizontal runs in a dark-pixel mask (table rules, not text or dark panels)."""
    min_length = max(60, dark.shape[1] // 16)
    runs = np.zeros_like(dark)
    for y in np.flatnonzero(dark.sum(axis=1) >= min_length):
        edges = np.flatnonzero(np.diff(np.r_[0, dark[y].astype(np.int8), 0]))
        for start, end in zip(edges[::2], edges[1::2]):
            if end - start >= min_length:
                runs[y, start:end] = True
    # A run with more of itself a few pixels away belongs to a solid band such as a browser
    # toolbar. That can hold light text, so it is left alone.
    reach = 8
    thick = np.zeros_like(runs)
    thick[reach:] |= runs[:-reach]
    thick[:-reach] |= runs[reach:]
    return runs & ~thick


def _trim_dark_side_margins(pixels: np.ndarray) -> np.ndarray:
    """
    Cut away dark columns beside a page shot on a dark background: they derail Tesseract's
    layout analysis on the rows next to them. Only the sides are trimmed, because a dark band
    across the top may be a browser toolbar, whose URL is evidence for document validation.
    """
    bright_columns = np.flatnonzero((pixels >= 140).mean(axis=0) > 0.5)
    if bright_columns.size < pixels.shape[1] * 0.4:
        return pixels
    return pixels[:, bright_columns[0]:bright_columns[-1] + 1].copy()


def prepare_for_ocr(img: Image.Image) -> Image.Image:
    """
    Primary OCR input: upscaled grayscale with ruled lines removed. Boxed cells such as a
    Grand Total printed inside a table border are dropped by Tesseract when the rules remain.
    """
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    gray = img.convert("RGB").convert("L")
    width, height = gray.size
    if width < 2000:
        gray = gray.resize((width * 2, height * 2), Image.Resampling.LANCZOS)
    pixels = _trim_dark_side_margins(np.array(gray))
    dark = pixels < 140
    pixels[_long_thin_runs(dark) | _long_thin_runs(dark.T).T] = 255
    return Image.fromarray(pixels)


def convert_pdf_to_images(pdf_path: Path) -> List[Image.Image]:
    """Convert up to first 3 pages of a PDF to PIL Images using pdf2image and Poppler."""
    poppler_dir = find_poppler_bin()
    if not HAS_PDF2IMAGE:
        raise RuntimeError("pdf2image library is not installed.")

    images = pdf2image.convert_from_path(
        str(pdf_path),
        first_page=1,
        last_page=3,
        poppler_path=poppler_dir if poppler_dir else None,
        dpi=200,
    )
    return images


def extract_text_from_pdf_digital(pdf_path: Path) -> str:
    """Fallback text extractor for digitally-born text-based PDFs."""
    if not HAS_PYPDF:
        return ""
    try:
        reader = pypdf.PdfReader(str(pdf_path))
        texts = []
        for page in reader.pages[:3]:
            t = page.extract_text()
            if t:
                texts.append(t)
        return "\n".join(texts)
    except Exception:
        return ""


def read_lines(img: Image.Image, psm: int) -> List[Dict[str, Any]]:
    """Run one Tesseract pass. Returns reading-order lines with their measured word confidences."""
    data = pytesseract.image_to_data(
        img,
        config=f"--oem 3 --psm {psm}",
        output_type=pytesseract.Output.DICT,
        timeout=OCR_TIMEOUT_SECONDS,
    )
    grouped: Dict[Tuple[int, int, int], List[Tuple[str, float]]] = {}
    for i, word in enumerate(data.get("text", [])):
        word = str(word).strip()
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if word and conf >= 0:
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            grouped.setdefault(key, []).append((word, conf))
    return [
        {
            "text": " ".join(w for w, _ in words),
            "confidence": round(sum(c for _, c in words) / len(words), 1),
            "words": len(words),
        }
        for words in grouped.values()
    ]


def calculate_genuine_confidence(lines: List[Dict[str, Any]]) -> float:
    """Word-weighted mean of Tesseract's own per-word confidence (0-100). 0.0 when nothing was read."""
    total_words = sum(line["words"] for line in lines)
    if not total_words:
        return 0.0
    return round(sum(line["confidence"] * line["words"] for line in lines) / total_words, 1)


# ---------------------------------------------------------------------------
# Structured Field Extraction Parsers
# ---------------------------------------------------------------------------

_INLINE = r"[^\S\r\n]*"  # horizontal whitespace only: a label's value must be on the same line


def extract_invoice_number(text: str) -> Optional[str]:
    """Extract invoice reference/number using priority regex patterns."""
    doc_word = r"(?:tax\s+invoice|invoice|inv|bill|receipt)"
    patterns = [
        # A number label makes even a short value trustworthy: "Invoice No. : 3"
        (rf"(?i)\b{doc_word}{_INLINE}(?:(?:no|num|number|ref|reference)\b|#)\.?{_INLINE}[:;#\-.]*{_INLINE}([A-Z0-9][A-Z0-9\-_/]{{0,29}})", 1),
        # Labels without the word "number": Invoice: INV-123, Bill #: B2026/01
        (rf"(?i)\b{doc_word}{_INLINE}[:#\-]{_INLINE}([A-Z0-9][A-Z0-9\-_/]{{2,29}})", 3),
        (rf"(?i)\b(?:reference|ref){_INLINE}[:.\-#]{_INLINE}([A-Z0-9][A-Z0-9\-_/]{{2,29}})", 3),
        # Standalone invoice tokens: INV-2026-0042, CLM-202611-0001, REC-9921
        (r"(?i)\b((?:INV|CLM|REC|BILL)[-_/][A-Z0-9\-_/]{3,25})\b", 3),
    ]
    for pattern, min_length in patterns:
        for match in re.finditer(pattern, text):
            val = re.sub(r"[.,;:/\-]+$", "", match.group(1).strip())
            if len(val) < min_length or not any(c.isdigit() for c in val):
                continue
            # Filter obvious false positives (dates)
            if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", val):
                continue
            return val
    return None


_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE_VALUE = (
    r"(\d{1,2}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{2,4}"
    r"|\d{4}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{1,2}"
    rf"|\d{{1,2}}[\s-]+{_MONTHS}[\s,-]+\d{{4}}"
    rf"|{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}})"
)
# Dates that are printed on a document but are not the date it was issued
_NON_INVOICE_DATE = re.compile(
    r"(?i)\b(?:due|birth|d\.?\s?o\.?\s?b|expiry|expires?|valid|delivery|joining|issue\s+of\s+card)\b"
)


def extract_invoice_date(text: str) -> Optional[date]:
    """Extract the printed invoice date. Returns None if the document does not show one."""
    labels = [
        r"(?:tax\s+)?invoice\s*date|inv\.?\s*date|bill\s*date|date\s*of\s*(?:invoice|issue)",
        r"dated",
        r"date",
    ]
    for label in labels:
        for line in text.splitlines():
            m = re.search(rf"(?i)\b(?:{label})\b\.?\W{{0,6}}{_DATE_VALUE}", line)
            if m and not _NON_INVOICE_DATE.search(line[: m.start(1)]):
                d = _parse_date_string(m.group(1))
                if d:
                    return d

    # No label: accept an unlabeled date only if it could really be the issue date
    for line in text.splitlines():
        if _NON_INVOICE_DATE.search(line):
            continue
        for m in re.finditer(rf"(?i)(?<![\d/.-]){_DATE_VALUE}(?![\d/-])", line):
            d = _parse_date_string(m.group(1))
            if d and d <= date.today():
                return d
    return None


def _parse_date_string(date_str: str) -> Optional[date]:
    """Parse various date format strings into date object."""
    date_str = re.sub(r"\s*[-/.]\s*", "-", date_str.strip())
    date_str = re.sub(r"[\s,]+", " ", date_str).strip()

    formats = [
        "%d-%m-%Y",
        "%d-%m-%y",
        "%Y-%m-%d",
        "%m-%d-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%b %d %Y",
        "%B %d %Y",
    ]
    for fmt in formats:
        try:
            parsed = datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue
        # A misread year (0217, 2971) is not a date this system can reason about
        return parsed if 1990 <= parsed.year <= date.today().year + 1 else None
    return None


_VENDOR_LABEL = re.compile(
    r"(?im)^\W*(?:vendor|merchant|seller|supplier|sold\s+by|billed\s+by|issued\s+by|company\s+name|from)"
    r"\s*[:\-]\s*(.{3,60})$"
)
# The buyer is printed beside or below these labels and must never be taken for the vendor
_BUYER_LABEL = re.compile(
    r"(?i)\b(?:bill(?:ed)?\s*to|ship(?:ped)?\s*to|sold\s*to|buyer|customer|consignee|recipient)\b"
)
_ENTITY_MARKER = re.compile(
    r"(?i)(?:\b(?:pvt|private|ltd|limited|llp|inc|corp|corporation|company|co"
    r"|technologies|solutions|enterprises?|infotech|systems|traders?|agencies|industries"
    r"|hardware|electronics|restaurant|cafe|bistro|hotel|kitchen|bakery"
    r"|airlines|airways|travels|logistics|supermarket|mart|stores?|stationery|pharmacy"
    r"|hospital|petrol|fuels|bureau|consulting|services)\b|&\s*sons\b)"
)
_NOT_A_VENDOR = re.compile(
    r"(?i)\b(?:tax\s+invoice|invoice|receipt|cash\s+memo|bill\s+of\s+supply|original|duplicate|copy"
    r"|gstin|phone|mobile|tel|fax|email|e-mail|website|address|welcome|order|date|dated|table|token"
    r"|terms|conditions|identity|hostel|college|university|department|father|mother|dob|gender"
    r"|blood|warden|emergency|student|roll\s+no|room\s+no|signature|signatory)\b"
)


def _vendor_candidate(line: str) -> str:
    """Trim OCR debris and anything to the right of a buyer label from a header line."""
    buyer = _BUYER_LABEL.search(line)
    if buyer:
        line = line[: buyer.start()]
    return line.strip(" |~_-:;,'\"`")


def _is_vendor_shaped(line: str) -> bool:
    if not 3 <= len(line) <= 60 or _NOT_A_VENDOR.search(line):
        return False
    return sum(c.isdigit() for c in line) <= len(line) * 0.35


def extract_vendor_name(text: str) -> Optional[str]:
    """Extract the seller's name. Returns None rather than guessing from arbitrary text."""
    # 1. Labeled vendor header: Vendor: XYZ, Merchant: ABC, Billed By: MNO
    for m in _VENDOR_LABEL.finditer(text):
        cand = _vendor_candidate(m.group(1))
        if _is_vendor_shaped(cand):
            return cand

    lines = [line.strip() for line in text.splitlines() if line.strip()][:12]

    # 2. Header line carrying a commercial entity marker. The line under a lone buyer label
    #    ("Billed to:" with the name below it) is the buyer, so it is skipped.
    candidates: List[str] = []
    after_buyer_label = False
    for line in lines:
        cand = _vendor_candidate(line)
        if after_buyer_label:
            after_buyer_label = False
            candidates.append("")
            continue
        after_buyer_label = bool(_BUYER_LABEL.search(line)) and len(cand) < 3
        candidates.append(cand)
        if _is_vendor_shaped(cand) and _ENTITY_MARKER.search(cand):
            return cand

    # 3. A name-shaped line directly above an address line (pin code or "number, street")
    for cand, following in zip(candidates, lines[1:]):
        words = re.findall(r"[A-Za-z&.']+", cand)
        looks_like_address = re.search(r"\b\d{6}\b|\d+\s*[,/-].*,", following)
        if (2 <= len(words) <= 6 and not re.search(r"\d", cand)
                and _is_vendor_shaped(cand) and looks_like_address):
            return cand
    return None


_MONEY = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
# Ordered by authority. Each tier is consulted only if every stronger tier found nothing.
_TOTAL_LABELS = [
    re.compile(r"(?i)\bgrand\s*-?\s*total\b"),
    re.compile(
        r"(?i)\b(?:total\s+(?:amount|payable|due)|invoice\s+(?:total|amount)|bill\s+amount"
        r"|net\s+(?:amount|payable|total)|amount\s+(?:payable|due|paid)|balance\s+due)\b"
    ),
    re.compile(r"(?i)(?<![a-z-])total\b(?!s)"),
]
# Lines that hold a subtotal, a tax figure or a tax-table footer rather than the bill's total
_NOT_GRAND_TOTAL = re.compile(
    r"(?i)\bsub[\s-]*total|\btaxable\b|\btotals\b|\bbefore\s+tax\b|\bexcl"
    r"|\btotal\s+(?:tax|gst|cgst|sgst|igst|vat|qty|quantity|items?|discount|savings|weight)\b"
    r"|\b(?:cgst|sgst|igst|discount|savings)\b"
)

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALE_WORDS = {
    "thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
    "million": 1_000_000, "crore": 10_000_000, "crores": 10_000_000,
}


def _words_to_number(phrase: str) -> Optional[int]:
    """Convert 'twenty two thousand eight hundred' to 22800. None if any word is not a number."""
    total = current = 0
    words = [w for w in re.findall(r"[a-z]+", phrase.lower()) if w != "and"]
    if not words:
        return None
    for word in words:
        if word in _NUMBER_WORDS:
            current += _NUMBER_WORDS[word]
        elif word == "hundred":
            current = max(current, 1) * 100
        elif word in _SCALE_WORDS:
            total += max(current, 1) * _SCALE_WORDS[word]
            current = 0
        else:
            return None
    return total + current


def extract_amount_in_words(text: str) -> Optional[float]:
    """Read the 'Rupees ... Only' line, an independent statement of the invoice total."""
    for line in text.splitlines():
        m = (re.search(r"(?i)\brupees?\s+(.+?)\s+only\b", line)
             or re.search(r"(?i)((?:[a-z]+[\s-]+)+)rupees?\s+only\b", line))
        if not m:
            continue
        parts = re.split(r"(?i)\bpais[ae]\b", m.group(1), maxsplit=1)
        rupees = _words_to_number(parts[0])
        paise = _words_to_number(parts[1]) if len(parts) > 1 else 0
        if rupees and paise is not None:
            return round(rupees + paise / 100, 2)
    return None


def _labeled_total(text: str) -> Optional[float]:
    lines = text.splitlines()
    for label in _TOTAL_LABELS:
        found = None
        for index, line in enumerate(lines):
            m = label.search(line)
            if not m or _NOT_GRAND_TOTAL.search(line):
                continue
            numbers = re.findall(_MONEY, line[m.end():])
            if not numbers and index + 1 < len(lines):
                # Value printed in its own cell, read onto the following line
                below = re.fullmatch(rf"\W*({_MONEY})\W*", lines[index + 1].strip())
                numbers = [below.group(1)] if below else []
            if numbers:
                value = float(numbers[-1].replace(",", ""))
                if value > 0:
                    found = value  # keep scanning: the last total on a bill is the final one
        if found is not None:
            return found
    return None


def extract_total_amount(text: str) -> Optional[float]:
    """
    Extract the grand total payable. Authority order is Grand Total, then payable/net amount
    labels, then a bare Total. Subtotals, tax figures and tax-table footers are never used.
    With no usable label, the amount written in words is the last resort.
    """
    labeled = _labeled_total(text)
    return labeled if labeled is not None else extract_amount_in_words(text)


def extract_currency(text: str) -> Optional[str]:
    """
    Detect the invoice currency. A symbol counts only when attached to a figure, because OCR
    noise produces stray $, EUR and GBP glyphs. Returns None when there is no evidence.
    """
    if "₹" in text or re.search(r"(?i)\b(?:INR|Rs\.?|Rupees?|Paisa|Paise|GSTIN|CGST|SGST|IGST)\b", text):
        return "INR"
    if re.search(r"\$\s?\d", text) or re.search(r"(?i)\b(?:USD|Dollars?)\b", text):
        return "USD"
    if re.search(r"€\s?\d", text) or re.search(r"(?i)\b(?:EUR|Euros?)\b", text):
        return "EUR"
    if re.search(r"£\s?\d", text) or re.search(r"(?i)\b(?:GBP|Pounds?\s+sterling)\b", text):
        return "GBP"
    return None


_CATEGORY_KEYWORDS = {
    "Travel & Commute": [
        "flight", "airline", "airlines", "airways", "boarding pass", "indigo", "air india", "delta",
        "cab", "taxi", "uber", "ola", "train", "railway", "irctc", "fuel", "petrol", "diesel", "toll",
    ],
    "Meals & Client Entertainment": [
        "restaurant", "cafe", "coffee", "dinner", "lunch", "food", "swiggy", "zomato", "dining",
        "meal", "meals", "kitchen", "bakery",
    ],
    "Office Supplies & Hardware": [
        "stationery", "paper", "printer", "toner", "hardware", "staples", "keyboard", "monitor",
        "desk", "office depot", "laptop",
    ],
    "Software & SaaS Subscriptions": [
        "software", "saas", "subscription", "license", "licence", "jetbrains", "github", "aws",
        "cloud", "adobe", "google workspace", "slack",
    ],
    "Lodging & Hotel Stay": [
        "hotel", "inn", "resort", "lodging", "room tariff", "marriott", "hilton", "oyo", "taj",
    ],
    "Telecom & Internet": [
        "telecom", "broadband", "airtel", "jio", "vodafone", "wifi", "mobile recharge", "postpaid",
    ],
    "Training & Professional Development": [
        "training", "certification", "course", "udemy", "coursera", "workshop", "conference",
    ],
    "Medical & Wellness": [
        "medical", "pharmacy", "clinic", "hospital", "medicine", "apollo", "wellness",
    ],
}


def extract_category(text: str, vendor: Optional[str] = "") -> Optional[str]:
    """
    Categorize the expense from whole-word evidence, weighting the vendor name. Returns None
    when nothing matches or the evidence is tied: an unidentified expense stays unidentified.
    """
    combined = f"{text} {vendor or ''}".lower()
    for cat in EXPENSE_CATEGORIES:
        if cat.lower() in combined:
            return cat

    scores: Dict[str, int] = {}
    for category, keywords in _CATEGORY_KEYWORDS.items():
        pattern = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in keywords) + r")\b")
        hits = len(set(pattern.findall(text.lower()))) + 3 * len(set(pattern.findall((vendor or "").lower())))
        if hits:
            scores[category] = hits
    if not scores:
        return None
    ranked = sorted(scores.values(), reverse=True)
    if len(ranked) > 1 and ranked[0] == ranked[1]:
        return None
    return max(scores, key=scores.get)


# ---------------------------------------------------------------------------
# Master OCR Extraction Entry Point
# ---------------------------------------------------------------------------

_EMPTY_FIELDS = {
    "invoice_number": "",
    "invoice_date": None,
    "vendor_name": "",
    "category": None,
    "amount": None,
    "currency": None,
}


def _unreadable_result(status: str, error: str, engine: str = "") -> Dict[str, Any]:
    """Result for a file that produced no text. Always carries a failed document validation."""
    validation = classify_and_validate_document("", ocr_status=status)
    return {
        "status": status,
        "error": error,
        "raw_text": "",
        "confidence": 0.0,
        "engine": engine,
        "document_validation": validation.to_dict(),
        "fields": dict(_EMPTY_FIELDS),
        "ocr_extracted_fields": {},
        "field_evidence": {},
        "missing_fields": [],
        "warnings": [],
    }


def _parse_fields(text: str) -> Dict[str, Any]:
    vendor = extract_vendor_name(text)
    return {
        "invoice_number": extract_invoice_number(text),
        "invoice_date": extract_invoice_date(text),
        "vendor_name": vendor,
        "amount": extract_total_amount(text),
        "currency": extract_currency(text),
    }


def _merge_missing(fields: Dict[str, Any], extra_text: str) -> None:
    """Fill only the gaps. The primary pass is the cleanest read, so it is never overridden."""
    for name, value in _parse_fields(extra_text).items():
        if fields.get(name) is None:
            fields[name] = value


def _source_line(lines: List[Dict[str, Any]], needles: List[str]) -> Optional[Dict[str, Any]]:
    """Find the OCR line a value was read from, matching whole tokens so '3' cannot match '2013'."""
    for needle in needles:
        pattern = re.compile(rf"(?<![\w.,/-]){re.escape(needle)}(?![\w/-]|[.,]\d)", re.IGNORECASE)
        for line in lines:
            if pattern.search(line["text"]):
                return line
    return None


def _field_evidence(fields: Dict[str, Any], lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-field provenance: the OCR line each value came from and Tesseract's confidence in it."""
    needles: Dict[str, List[str]] = {}
    if fields.get("invoice_number"):
        needles["invoice_number"] = [str(fields["invoice_number"])]
    if fields.get("vendor_name"):
        needles["vendor_name"] = [str(fields["vendor_name"])]
    if fields.get("invoice_date"):
        d = fields["invoice_date"]
        needles["invoice_date"] = [
            d.strftime(f) for f in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y", "%Y-%m-%d", "%d %b %Y", "%b %d")
        ]
    if fields.get("amount") is not None:
        amount = float(fields["amount"])
        needles["amount"] = [f"{amount:,.2f}", f"{amount:.2f}", f"{amount:,.0f}", "rupees"]

    evidence = {}
    for name, candidates in needles.items():
        line = _source_line(lines, candidates)
        evidence[name] = {
            "source_text": line["text"] if line else None,
            "confidence": line["confidence"] if line else None,
        }
    return evidence


def _load_pages(file_path: Path, mime_type: str, tess_available: bool) -> Tuple[List[Image.Image], str]:
    """Return (page images, PDF text layer). Raises if the file cannot be opened at all."""
    is_pdf = file_path.suffix.lower() == ".pdf" or "pdf" in (mime_type or "").lower()
    if not is_pdf:
        image = Image.open(file_path)
        image.load()
        return [image], ""

    if tess_available and HAS_PDF2IMAGE and find_poppler_bin():
        try:
            return convert_pdf_to_images(file_path), ""
        except Exception as exc:
            digital_text = extract_text_from_pdf_digital(file_path)
            if not digital_text:
                raise RuntimeError(f"PDF rendering error: {exc}") from exc
            return [], digital_text
    return [], extract_text_from_pdf_digital(file_path)


def process_invoice_file(file_path: Path, mime_type: str = "") -> Dict[str, Any]:
    """
    Main extraction pipeline:
    1. Check Tesseract availability.
    2. Convert PDF to images or load image with Pillow.
    3. Read the rule-free upscaled page with Tesseract; a value missing from that read, or a
       document not yet recognised, triggers further passes using other layout assumptions.
    4. Classify the document, then parse invoice number, date, vendor, category, grand total, currency.
    5. Return a structured result. document_validation is always present and is_valid is True
       only for a positively identified invoice, so callers can fail closed.
    """
    file_path = Path(file_path)
    if not file_path.is_file():
        return _unreadable_result("FAILED", f"Invoice file not found at {file_path}")

    tess_available = is_tesseract_available()
    try:
        images, digital_pdf_text = _load_pages(file_path, mime_type, tess_available)
    except Exception as exc:
        return _unreadable_result("FAILED", f"Failed to load image/PDF file: {exc}")

    if images and not tess_available or not images and not digital_pdf_text and not tess_available:
        return _unreadable_result(
            "UNAVAILABLE",
            "The Tesseract OCR engine is not installed or configured on this server.",
        )

    lines: List[Dict[str, Any]] = []
    engine = "PDF text layer"
    confidence = 90.0 if digital_pdf_text else 0.0  # Digital PDF text has high fidelity
    full_text = digital_pdf_text.strip()
    fields = _parse_fields(full_text)

    if images:
        engine = f"Tesseract {pytesseract.get_tesseract_version()}"
        try:
            for image in images:
                lines.extend(read_lines(prepare_for_ocr(image), psm=6))
            confidence = calculate_genuine_confidence(lines)
            full_text = "\n".join(line["text"] for line in lines)
            fields = _parse_fields(full_text)

            for psm in (4, 11):
                validation = classify_and_validate_document(full_text, mime_type=mime_type)
                if validation.is_valid and all(v is not None for v in fields.values()):
                    break
                extra: List[Dict[str, Any]] = []
                for image in images:
                    extra.extend(read_lines(preprocess_image(image), psm=psm))
                extra_text = "\n".join(line["text"] for line in extra)
                _merge_missing(fields, extra_text)
                lines.extend(extra)
                full_text = f"{full_text}\n{extra_text}".strip()
        except RuntimeError as exc:  # pytesseract raises this on timeout
            return _unreadable_result("FAILED", f"OCR did not complete: {exc}", engine)

    if not full_text:
        return _unreadable_result(
            "FAILED", "OCR completed but no readable text could be recognized in the document.", engine
        )

    val_res = classify_and_validate_document(full_text, ocr_status="SUCCESS", mime_type=mime_type)

    if not val_res.is_valid:
        # Nothing read from a rejected document is passed on as if it were invoice data
        return {
            "status": "UNCLEAR_DOCUMENT" if val_res.category == DocumentCategory.UNCLEAR_DOCUMENT else "INVALID_DOCUMENT",
            "raw_text": sanitize_ocr_text_for_storage(full_text, val_res.category),
            "confidence": confidence,
            "engine": engine,
            "error": val_res.user_message,
            "document_validation": val_res.to_dict(),
            "fields": dict(_EMPTY_FIELDS),
            "ocr_extracted_fields": {},
            "field_evidence": {},
            "missing_fields": [],
            "warnings": [],
        }

    inv_num, inv_date = fields["invoice_number"], fields["invoice_date"]
    vendor, amount, currency = fields["vendor_name"], fields["amount"], fields["currency"]
    category = extract_category(full_text, vendor)

    warnings: List[str] = []
    amount_in_words = extract_amount_in_words(full_text)
    if amount is not None and amount_in_words is not None and abs(amount - amount_in_words) > 0.01:
        warnings.append(
            f"Grand total read as {amount:,.2f} but the amount in words says {amount_in_words:,.2f}."
        )

    mandatory = {
        "Invoice Number": inv_num,
        "Invoice Date": inv_date,
        "Vendor Name": vendor,
        "Grand Total": amount,
    }
    missing = [label for label, value in mandatory.items() if not value]
    for label, value in (("Expense Category", category), ("Currency", currency)):
        if not value:
            missing.append(label)

    extracted_count = sum(bool(v) for v in mandatory.values())
    if extracted_count == len(mandatory) and confidence >= MIN_OCR_CONFIDENCE_THRESHOLD and not warnings:
        status = "SUCCESS"
    elif extracted_count >= 1:
        status = "PARTIAL"
    else:
        status = "FAILED"

    return {
        "status": status,
        "raw_text": full_text,
        "confidence": confidence,
        "engine": engine,
        "error": None,
        "document_validation": val_res.to_dict(),
        "fields": {
            "invoice_number": inv_num or "",
            "invoice_date": inv_date,
            "vendor_name": vendor or "",
            "category": category,
            "amount": amount,
            "currency": currency,
        },
        "ocr_extracted_fields": {
            "invoice_number": inv_num,
            "invoice_date": inv_date.isoformat() if inv_date else None,
            "vendor_name": vendor,
            "category": category,
            "amount": amount,
            "currency": currency,
        },
        "field_evidence": _field_evidence(fields, lines),
        "missing_fields": missing,
        "warnings": warnings,
    }
