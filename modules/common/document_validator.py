"""
Document Classifier and Validator Module
Distinguishes genuine expense invoices and receipts from invalid documents such as:
- Government Identity Cards: Aadhaar, PAN, Passports, Driving Licences, Voter IDs (EPIC)
- Institutional Identity Cards: Student/College IDs, Employee ID Cards, Hostel IDs
- Non-invoice documents: Browser screenshots, web pages, resumes, certificates, general letters, random images
- Unclear / unreadable documents: Blank, low-resolution, or blurred scans

Enforces strict multi-signal scoring to ensure:
1. True identity cards are rejected with a clear user message.
2. Browser screenshots and web pages are rejected as non-invoices.
3. Single isolated keywords (e.g. 'total' or 'invoice') alone never classify a document as an invoice.
4. Genuine invoices containing employee IDs or customer IDs are NOT falsely rejected.
5. Backend validation stops direct submission attempts.
6. Raw sensitive personal data is never displayed or leaked.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Any


class DocumentCategory(Enum):
    GENUINE_INVOICE = "GENUINE_INVOICE"
    IDENTITY_DOCUMENT = "IDENTITY_DOCUMENT"
    NON_INVOICE = "NON_INVOICE"
    UNCLEAR_DOCUMENT = "UNCLEAR_DOCUMENT"


@dataclass
class DocumentValidationResult:
    is_valid: bool
    category: DocumentCategory
    document_type_name: str
    confidence_score: float
    user_message: str
    detected_invoice_signals: List[str] = field(default_factory=list)
    detected_id_signals: List[str] = field(default_factory=list)
    detected_non_invoice_signals: List[str] = field(default_factory=list)
    rejection_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "category": self.category.value,
            "document_type_name": self.document_type_name,
            "confidence_score": round(self.confidence_score, 2),
            "user_message": self.user_message,
            "detected_invoice_signals": self.detected_invoice_signals,
            "detected_id_signals": self.detected_id_signals,
            "detected_non_invoice_signals": self.detected_non_invoice_signals,
            "rejection_reason": self.rejection_reason,
        }


# =============================================================================
# Regular Expression Patterns for Identity Documents & Invoices
# =============================================================================

# Aadhaar 12-digit pattern (e.g. 1234 5678 9012 or 1234-5678-9012)
AADHAAR_NUM_RE = re.compile(r"\b[2-9][0-9]{3}[\s-][0-9]{4}[\s-][0-9]{4}\b")

# Indian PAN 10-character alphanumeric pattern (5 letters, 4 numbers, 1 letter)
PAN_NUM_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")

# Indian Driving Licence patterns
DL_NUM_RE = re.compile(r"\b[A-Z]{2}[0-9]{2}[ -]?[0-9]{11}\b|\b[A-Z]{2}-[0-9]{13}\b|\bDL[- ]?[0-9]{2,}\b", re.IGNORECASE)

# Indian Passport Number pattern (Letter followed by 7 digits)
PASSPORT_NUM_RE = re.compile(r"\b[A-Z][0-9]{7}\b")

# Voter ID / EPIC Number pattern (3 letters followed by 7 digits)
EPIC_NUM_RE = re.compile(r"\b[A-Z]{3}[0-9]{7}\b")

# GSTIN Pattern for Indian Tax Invoices (2 state digits, 10 PAN chars, 1 entity, 1 'Z', 1 checksum)
GSTIN_RE = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}\b")

# Invoice Number Pattern
INVOICE_NUM_LABEL_RE = re.compile(
    r"\b(?:invoice|tax\s+invoice|bill|receipt)\s*(?:no|num|number|#)?[:\s-]*([A-Z0-9\/-]+)",
    re.IGNORECASE,
)

# Total Amount Pattern
TOTAL_AMOUNT_LABEL_RE = re.compile(
    r"\b(?:grand\s*total|total\s*amount|net\s*payable|amount\s*payable|total\s*due|net\s*amount|balance\s*due)\b"
    r"|^\W*total\b\W*(?:[a-z.]{0,4}\W*)?\d",
    re.IGNORECASE | re.MULTILINE,
)

# A printed money figure: 1,372.00 / 450.00. A document with none cannot bill anything.
MONEY_VALUE_RE = re.compile(r"\b\d[\d,]*\.\d{2}\b")

# Address-bar URL with no scheme or www, as OCR reads it: name.com/account/checkout/contact
BARE_URL_RE = re.compile(
    r"\b(?:[a-z0-9-]+\.)+(?:com|net|org|in|io|co|ai|dev|app|gov|edu)(?:\.[a-z]{2})?/[^\s]+",
    re.IGNORECASE,
)

# Attributes printed on ID cards of any issuer. Tolerant of the way OCR renders them on
# laminated or photographed cards. Two or more without billing structure identify a card.
PERSONAL_CARD_MARKERS = {
    "date of birth": r"\bd\s?\.?\s?o\s?\.?\s?b\b|\bdate\s+of\s+birth\b",
    "blood group": r"\bblood\s*group\b",
    "holder signature": r"\bholder'?s?\s*sign",
    "parentage": r"\b[sdw]/o\b|\bfather'?s?\s+name\b",
    "emergency contact": r"\bemergency\s+contact\b",
    "residency": r"\bhostel(?:ler)?\b|\bwarden\b",
    "card title": r"\bidentity\s+card\b|\bid\s+card\b",
    "institution": r"\bcollege\b|\buniversity\b|\binstitute\s+of\b",
    "enrolment": r"\broll\s*no\b|\benrol+ment\s+no\b|\bstudent\b",
}


def classify_and_validate_document(
    text: str,
    ocr_status: str = "SUCCESS",
    mime_type: str = "",
) -> DocumentValidationResult:
    """
    Classify extracted OCR text into document categories and determine validity.

    Outcomes:
    - GENUINE_INVOICE: Allows submission (requires at least 2 distinct invoice signal categories).
    - IDENTITY_DOCUMENT: Blocked immediately with user guidance.
    - NON_INVOICE: Blocked (browser screenshots, web pages, certificates, resumes, etc.).
    - UNCLEAR_DOCUMENT: If OCR failed, image is unreadable, or text has ambiguous single keyword.
    """
    clean_text = (text or "").strip()
    lower_text = clean_text.lower()

    # 1. Check for empty or unreadable text (< 15 characters)
    if not clean_text or len(clean_text) < 15:
        return DocumentValidationResult(
            is_valid=False,
            category=DocumentCategory.UNCLEAR_DOCUMENT,
            document_type_name="Unclear Document",
            confidence_score=0.0,
            user_message="Unclear document image. Please upload a clearer invoice or receipt document.",
            rejection_reason="Document contains insufficient or unreadable text for verification.",
        )

    id_signals: List[str] = []
    invoice_signals: List[str] = []
    non_invoice_signals: List[str] = []

    # -------------------------------------------------------------------------
    # 2. Check for Identity Documents
    # -------------------------------------------------------------------------
    # Aadhaar signals
    has_aadhaar_kw = any(k in lower_text for k in [
        "aadhaar", "uidai", "unique identification authority",
        "mera aadhaar", "meriaadhaar", "enrolment no", "enrollment no",
        "help@uidai.gov.in"
    ])
    has_aadhaar_pattern = bool(AADHAAR_NUM_RE.search(clean_text))
    if has_aadhaar_kw:
        id_signals.append("Aadhaar UIDAI keyword")
    if has_aadhaar_pattern:
        id_signals.append("12-digit Aadhaar pattern")

    # PAN card signals
    has_pan_kw = any(k in lower_text for k in [
        "permanent account number", "income tax department",
        "income tax", "pan card"
    ])
    has_pan_pattern = bool(PAN_NUM_RE.search(clean_text))
    if has_pan_kw:
        id_signals.append("Income Tax Department / PAN keyword")
    if has_pan_pattern and ("father" in lower_text or "income tax" in lower_text or "permanent account" in lower_text):
        id_signals.append("PAN Card format identifier")

    # Driving Licence signals
    has_dl_kw = any(k in lower_text for k in [
        "driving licence", "driving license", "motor vehicles department",
        "transport department", "licence to drive", "license to drive",
        "authorization to drive", "non-transport", "form 7"
    ])
    has_dl_pattern = bool(DL_NUM_RE.search(clean_text))
    if has_dl_kw:
        id_signals.append("Driving Licence keyword")
    if has_dl_pattern and has_dl_kw:
        id_signals.append("Driving Licence number pattern")

    # Passport signals
    has_passport_kw = any(k in lower_text for k in [
        "republic of india", "passport", "passeport", "place of birth",
        "place of issue", "type p", "code ind"
    ]) and ("nationality" in lower_text or "republic" in lower_text or "given name" in lower_text)
    if has_passport_kw:
        id_signals.append("Passport authority keyword")

    # Voter ID signals
    has_voter_kw = any(k in lower_text for k in [
        "election commission of india", "elector photo identity",
        "epic no", "voter id", "voter identity card", "electoral registration"
    ])
    if has_voter_kw:
        id_signals.append("Election Commission / Voter ID keyword")

    # Student / College ID signals
    has_student_kw = any(k in lower_text for k in [
        "student id", "student identity card", "college id", "college identity card",
        "university identity card", "campus id", "school id"
    ])
    has_student_attrs = any(k in lower_text for k in [
        "roll no", "roll number", "enrolment no", "enrollment no", "reg no", "registration no",
        "course :", "branch :", "academic year", "semester :", "principal", "dean", "student sign"
    ])
    if (has_student_kw and has_student_attrs) or ("student identity card" in lower_text or "college id card" in lower_text):
        id_signals.append("Student / College ID keyword & attributes")

    # Hostel ID signals
    has_hostel_kw = any(k in lower_text for k in [
        "hostel", "hall of residence", "warden", "room no", "room number", "block no",
        "mess card", "inmate", "resident id", "hostel identity card", "hostel id"
    ])
    has_hostel_attrs = any(k in lower_text for k in [
        "identity card", "id card", "roll no", "block", "room", "warden", "college",
        "institute", "valid till", "valid upto", "resident"
    ])
    if has_hostel_kw and (has_hostel_attrs or "identity card" in lower_text or "id card" in lower_text):
        id_signals.append("Hostel Identity Card keyword & attributes")

    # Employee ID Card signals (Identity card header + personal demographics without tax/gstin/invoice lines)
    has_empid_card_title = any(k in lower_text for k in [
        "employee identity card", "employee id card", "staff identity card",
        "staff id card", "company identity card"
    ]) or ("identity card" in lower_text and any(k in lower_text for k in ["blood group", "emergency contact", "date of joining"]))
    if has_empid_card_title:
        id_signals.append("Employee Identity Card title/attributes")

    # Attributes shared by ID cards of any issuer
    personal_markers = [
        name for name, pattern in PERSONAL_CARD_MARKERS.items()
        if re.search(pattern, clean_text, re.IGNORECASE)
    ]
    has_personal_card_markers = len(personal_markers) >= 2
    if has_personal_card_markers:
        id_signals.append(f"Personal ID card attributes ({', '.join(personal_markers[:4])})")

    # Supporting demographic attributes
    has_id_demographics = any(k in lower_text for k in [
        "father's name", "fathers name", "date of birth", "d.o.b", "dob :",
        "blood group", "emergency contact", "gender :", "sex : male", "sex : female"
    ])
    if has_id_demographics and len(id_signals) > 0:
        id_signals.append("Personal identity demographic attributes")

    # -------------------------------------------------------------------------
    # 3. Check for Browser Screenshots / Webpages / Non-Invoice UI
    # -------------------------------------------------------------------------
    browser_url_match = bool(re.search(
        r"https?://[a-zA-Z0-9\-\.]+(?::[0-9]+)?(?:/[^\s]*)?|\b(?:localhost|127\.0\.0\.1)(?::[0-9]+)?\b|\bwww\.[a-zA-Z0-9\-]+\.[a-zA-Z]{2,}\b|\b(?:chrome|firefox|edge)://",
        clean_text,
        re.IGNORECASE,
    ))
    if browser_url_match or BARE_URL_RE.search(clean_text):
        non_invoice_signals.append("Browser URL bar / web domain pattern")

    browser_ui_tokens = [
        "new tab", "search google or type a url", "search google or type url",
        "bookmarks", "extensions", "inspect element", "developer tools",
        "view page source", "address bar", "incognito", "ctrl+t", "ctrl+w",
        "chrome://", "edge://", "about:blank"
    ]
    if any(k in lower_text for k in browser_ui_tokens):
        non_invoice_signals.append("Browser UI chrome / navigation elements")

    web_page_chrome = [
        "sign in", "sign up", "log in", "login", "create account", "forgot password",
        "terms of service", "privacy policy", "cookie policy", "accept all cookies",
        "all rights reserved", "navigation", "dashboard - ", "github, inc.",
        "documentation", "get started", "pricing", "contact sales",
        "built with streamlit", "search documentation", "skip to content",
        "order summary", "next step", "add to cart", "first name", "last name",
        "address line 1", "zip/postal code", "ask gemini", "share your experience",
    ]
    matched_web_chrome = [k for k in web_page_chrome if k in lower_text]
    if len(matched_web_chrome) >= 2:
        non_invoice_signals.append(f"Webpage navigation & footer markers ({', '.join(matched_web_chrome[:3])})")

    # -------------------------------------------------------------------------
    # 4. Extract Structured Invoice Signals (Categorized)
    # -------------------------------------------------------------------------
    has_inv_header = any(k in lower_text for k in [
        "tax invoice", "commercial invoice", "retail invoice", "purchase invoice",
        "cash receipt", "payment receipt", "sales receipt", "official receipt",
        "retail bill", "cash bill", "restaurant bill", "food bill", "hotel bill",
        "bill of supply", "tax receipt", "expense receipt", "booking receipt",
        "invoice", "cash memo"
    ])
    if has_inv_header:
        invoice_signals.append("Invoice / Receipt header")

    has_tax_info = bool(GSTIN_RE.search(clean_text)) or any(k in lower_text for k in [
        "gstin", "cgst", "sgst", "igst", "tax invoice", "hsn/sac", "vat no", "tin no"
    ])
    if has_tax_info:
        invoice_signals.append("GST / Tax information")

    has_total_amount = bool(TOTAL_AMOUNT_LABEL_RE.search(clean_text)) or any(k in lower_text for k in [
        "total amount", "grand total", "net payable", "amount due", "invoice total"
    ])
    if has_total_amount:
        invoice_signals.append("Total / Billing amount line")

    has_inv_num = bool(INVOICE_NUM_LABEL_RE.search(clean_text)) or any(k in lower_text for k in [
        "inv no", "inv #", "bill no", "receipt no", "invoice #", "invoice number"
    ])
    if has_inv_num:
        invoice_signals.append("Invoice / Bill number label")

    has_calc_items = bool(re.search(
        r"\b(?:subtotal|sub-total|qty|quantity|unit\s+price|rate|net\s+payable|balance\s+due|round(?:ed)?\s+off)\b",
        lower_text,
    ))
    if has_calc_items:
        invoice_signals.append("Line items / financial calculation keywords")

    has_commercial_vendor = bool(re.search(
        r"\b(?:pvt\s+ltd|private\s+limited|llp|inc\.|corp|technologies|solutions|restaurant|cafe|hotel"
        r"|supermarket|mart|store|stationery|pharmacy|hospital|petrol|fuels|airlines)\b",
        lower_text,
    ))
    if has_commercial_vendor:
        invoice_signals.append("Commercial merchant / vendor details")

    # -------------------------------------------------------------------------
    # 5. Classification Decision
    # -------------------------------------------------------------------------

    # 5A. Identity Document Classification
    is_aadhaar = has_aadhaar_kw and (has_aadhaar_pattern or "government of india" in lower_text or "dob" in lower_text) and len(invoice_signals) <= 1
    is_pan = has_pan_kw and (has_pan_pattern or "father" in lower_text or "government of india" in lower_text) and len(invoice_signals) <= 1
    is_dl = has_dl_kw and (has_dl_pattern or "transport" in lower_text or "drive" in lower_text or "dob" in lower_text) and len(invoice_signals) <= 1
    is_passport = has_passport_kw and len(invoice_signals) <= 1
    is_voter = has_voter_kw and len(invoice_signals) <= 1
    is_student_id = (has_student_kw and has_student_attrs or "student identity card" in lower_text or "college id card" in lower_text) and len(invoice_signals) <= 1
    is_hostel_id = has_hostel_kw and (has_hostel_attrs or "identity card" in lower_text or "id card" in lower_text) and len(invoice_signals) <= 1
    is_employee_id_card = has_empid_card_title and len(invoice_signals) <= 1
    is_generic_id_card = (
        (("identity card" in lower_text or "id card" in lower_text) and len(id_signals) >= 1)
        or has_personal_card_markers
    ) and len(invoice_signals) <= 1

    if is_aadhaar or is_pan or is_dl or is_passport or is_voter or is_student_id or is_hostel_id or is_employee_id_card or is_generic_id_card:
        doc_name = (
            "Aadhaar Card" if is_aadhaar else
            "PAN Card" if is_pan else
            "Driving Licence" if is_dl else
            "Passport" if is_passport else
            "Voter ID Card" if is_voter else
            "Student ID Card" if is_student_id else
            "Hostel Identity Card" if is_hostel_id else
            "Employee ID Card" if is_employee_id_card else
            "Identity Card"
        )
        return DocumentValidationResult(
            is_valid=False,
            category=DocumentCategory.IDENTITY_DOCUMENT,
            document_type_name=doc_name,
            confidence_score=95.0,
            user_message=f"Invalid document: {doc_name} detected. Please upload a genuine expense invoice or receipt.",
            detected_id_signals=id_signals,
            detected_invoice_signals=invoice_signals,
            rejection_reason=f"Identified government or institutional identity document ({doc_name}).",
        )

    if len(id_signals) >= 2 and len(invoice_signals) == 0:
        return DocumentValidationResult(
            is_valid=False,
            category=DocumentCategory.IDENTITY_DOCUMENT,
            document_type_name="Identity Document",
            confidence_score=90.0,
            user_message="Invalid document. Please upload a genuine expense invoice or receipt.",
            detected_id_signals=id_signals,
            detected_invoice_signals=invoice_signals,
            rejection_reason="Document contains identity-card demographic indicators without invoice signals.",
        )

    # 5B. Browser Screenshot / Web Page Check
    # If browser chrome or URLs are present without verified tax invoice structure, REJECT as non-invoice.
    if len(non_invoice_signals) >= 1:
        # Check if this could be an official e-invoice PDF download
        is_authentic_e_invoice = has_tax_info and has_total_amount and has_inv_header and len(invoice_signals) >= 3
        if not is_authentic_e_invoice:
            return DocumentValidationResult(
                is_valid=False,
                category=DocumentCategory.NON_INVOICE,
                document_type_name="Browser Screenshot / Web Page",
                confidence_score=92.0,
                user_message="Invalid document: Browser screenshot or web page detected. Please upload a genuine expense invoice or receipt.",
                detected_invoice_signals=invoice_signals,
                detected_id_signals=id_signals,
                detected_non_invoice_signals=non_invoice_signals,
                rejection_reason="Document identified as browser screenshot or webpage lacking official invoice billing structure.",
            )

    # 5C. Genuine Invoice / Receipt Validation (Strict Multi-Signal Requirement)
    # A genuine invoice MUST have at least 2 distinct signal categories (e.g. Header + Total, or Tax + Total),
    # and those must describe a bill: something identifying it, and either a charge or a printed figure.
    identifies_a_bill = has_inv_header or has_inv_num
    states_a_charge = has_total_amount or bool(MONEY_VALUE_RE.search(clean_text))
    if len(invoice_signals) >= 2 and identifies_a_bill and states_a_charge:
        doc_type = "Tax Invoice" if "GST / Tax information" in invoice_signals else "Expense Receipt"
        return DocumentValidationResult(
            is_valid=True,
            category=DocumentCategory.GENUINE_INVOICE,
            document_type_name=doc_type,
            confidence_score=92.0,
            user_message="Genuine invoice / receipt verified.",
            detected_invoice_signals=invoice_signals,
            detected_id_signals=id_signals,
            detected_non_invoice_signals=non_invoice_signals,
        )

    # 5D. Single keyword / Isolated signal check
    # A single keyword (e.g. just the word 'total' or 'invoice') is INSUFFICIENT to validate a document.
    if invoice_signals:
        return DocumentValidationResult(
            is_valid=False,
            category=DocumentCategory.UNCLEAR_DOCUMENT,
            document_type_name="Unclear Document",
            confidence_score=40.0,
            user_message="Document contains insufficient invoice evidence. Please upload a complete, clear expense invoice or receipt.",
            detected_invoice_signals=invoice_signals,
            detected_id_signals=id_signals,
            detected_non_invoice_signals=non_invoice_signals,
            rejection_reason=f"Invoice signals ({', '.join(invoice_signals)}) detected without corroborating billing data.",
        )

    # 5E. Non-Invoice Document (resumes, certificates, essays, random text)
    return DocumentValidationResult(
        is_valid=False,
        category=DocumentCategory.NON_INVOICE,
        document_type_name="Non-Invoice Document",
        confidence_score=85.0,
        user_message="Invalid document. Please upload a genuine expense invoice or receipt.",
        detected_invoice_signals=invoice_signals,
        detected_id_signals=id_signals,
        detected_non_invoice_signals=non_invoice_signals,
        rejection_reason="Uploaded file does not contain billing, tax, or receipt transaction data.",
    )


def sanitize_ocr_text_for_storage(text: str, category: DocumentCategory) -> str:
    """
    Ensure raw sensitive personal identifiers from identity documents are not stored in SQLite.
    If document is an identity card, return sanitized summary rather than personal numbers.
    """
    if category == DocumentCategory.IDENTITY_DOCUMENT:
        return "[REDACTED IDENTITY DOCUMENT CONTENT - NOT STORED PER PRIVACY POLICY]"
    return text
