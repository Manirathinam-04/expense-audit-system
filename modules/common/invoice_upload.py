"""
Invoice Upload & Validation Module
Handles file validation, size limits, secure disk storage, and preview rendering.
Phase 1 Foundation: Secure storage and metadata validation (OCR deferred to Phase 2).
"""

import io
import os
import re
import time
import uuid
import warnings
from html import escape
from pathlib import Path
from typing import Tuple, Dict, Any, Optional, List
from PIL import Image
import streamlit as st

try:
    from config import (
        UPLOADS_DIR,
        ALLOWED_EXTENSIONS,
        MAX_FILE_SIZE_BYTES,
        MAX_FILE_SIZE_MB,
        MAX_INVOICE_IMAGE_PIXELS,
        ORPHAN_UPLOAD_MAX_AGE_HOURS,
    )
    from database.db_connection import execute_query
    from database.models import get_authorized_invoice
    from authentication.authorization import AuthorizationError
except ImportError:
    from expense_audit_system.config import (
        UPLOADS_DIR,
        ALLOWED_EXTENSIONS,
        MAX_FILE_SIZE_BYTES,
        MAX_FILE_SIZE_MB,
        MAX_INVOICE_IMAGE_PIXELS,
        ORPHAN_UPLOAD_MAX_AGE_HOURS,
    )
    from expense_audit_system.database.db_connection import execute_query
    from expense_audit_system.database.models import get_authorized_invoice
    from expense_audit_system.authentication.authorization import AuthorizationError

# Decompression-bomb protection for every image Pillow opens in this process
Image.MAX_IMAGE_PIXELS = MAX_INVOICE_IMAGE_PIXELS

# Pillow format name expected for each allowed image extension
_IMAGE_FORMAT_BY_EXT = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG"}
# Names produced by save_invoice_file(); only these are ever removed by cleanup
_GENERATED_NAME = re.compile(r"^CLM-\d{6}(-\d{4})?_[0-9a-f]{10}\.(jpg|jpeg|png|pdf)$")


def _open_image_safely(content_bytes: bytes) -> Tuple[Optional[str], Optional[str]]:
    """Return (pillow_format, error). Rejects oversized/bomb images before decoding pixels."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content_bytes)) as image:
                width, height = image.size
                if width * height > MAX_INVOICE_IMAGE_PIXELS:
                    return None, "Image dimensions are too large to process safely."
                fmt = image.format
                image.verify()  # structural integrity check
        return fmt, None
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None, "Image dimensions are too large to process safely."
    except Exception:
        return None, "Corrupt or invalid image file. Please upload a genuine JPG or PNG receipt."


def validate_invoice_file(uploaded_file) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Validate an uploaded invoice file against allowed types and maximum file size.
    Performs content (magic-bytes) verification and requires the content to match the
    file extension, preventing extension spoofing and MIME mismatches.
    Returns: (is_valid: bool, error_message: str, metadata: dict)
    """
    if uploaded_file is None:
        return False, "No file uploaded. Please attach an invoice receipt.", {}

    original_filename = uploaded_file.name
    file_size = uploaded_file.size

    # 1. Size Validation
    if file_size == 0:
        return False, "Uploaded file is empty (0 bytes).", {}

    if file_size > MAX_FILE_SIZE_BYTES:
        return (
            False,
            f"File exceeds maximum allowed size of {MAX_FILE_SIZE_MB}MB. (Current: {file_size / (1024 * 1024):.2f}MB)",
            {},
        )

    # 2. Extension Validation
    ext = Path(original_filename).suffix.lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        return (
            False,
            f"Unsupported file format '.{ext}'. Allowed formats: JPG, PNG, PDF.",
            {},
        )

    # Read bytes for deep inspection
    uploaded_file.seek(0)
    content_bytes = uploaded_file.read()
    uploaded_file.seek(0)

    # 3. Content Inspection (must match the extension)
    if ext in _IMAGE_FORMAT_BY_EXT:
        fmt, error = _open_image_safely(content_bytes)
        if error:
            return False, error, {}
        expected = _IMAGE_FORMAT_BY_EXT[ext]
        if fmt != expected:
            return (
                False,
                f"File content ({fmt or 'unknown'}) does not match the '.{ext}' extension. "
                f"Please upload the original {expected} file.",
                {},
            )
        detected_mime = "image/jpeg" if expected == "JPEG" else "image/png"
    else:  # pdf
        if not content_bytes.startswith(b"%PDF-"):
            return False, "Invalid PDF header. Uploaded document is not a genuine PDF file.", {}
        detected_mime = "application/pdf"

    metadata = {
        "original_filename": original_filename,
        "extension": ext,
        "size_bytes": file_size,
        "size_formatted": f"{file_size / 1024:.1f} KB" if file_size < 1024 * 1024 else f"{file_size / (1024 * 1024):.2f} MB",
        "mime_type": detected_mime,
    }

    return True, "", metadata


def save_invoice_file(uploaded_file, claim_reference: str) -> Tuple[bool, str, str]:
    """
    Securely persist the validated file to disk with a collision-resistant filename.
    Returns: (success: bool, error_msg: str, stored_filename: str)
    """
    try:
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        ext = Path(uploaded_file.name).suffix.lower().lstrip(".")
        unique_token = uuid.uuid4().hex[:10]
        stored_filename = f"{claim_reference}_{unique_token}.{ext}"
        destination_path = UPLOADS_DIR / stored_filename

        uploaded_file.seek(0)
        with open(destination_path, "wb") as f:
            f.write(uploaded_file.read())

        return True, "", stored_filename
    except Exception as e:
        return False, f"Failed to securely save receipt: {str(e)}", ""


def get_invoice_path(stored_filename: str) -> Optional[Path]:
    """Resolve stored filename to absolute path, guarding against path traversal."""
    if not stored_filename:
        return None
    # Sanitize basename to prevent directory traversal
    clean_name = os.path.basename(str(stored_filename).replace("\\", "/"))
    if clean_name in ("", ".", ".."):
        return None
    target = UPLOADS_DIR / clean_name
    if target.exists() and target.is_file():
        return target
    return None


def render_invoice_preview(stored_filename: str, original_name: str = "", mime_type: str = "") -> None:
    """Render an interactive preview card for an invoice in Streamlit."""
    file_path = get_invoice_path(stored_filename)
    display_name = original_name or stored_filename

    if not file_path:
        st.warning(
            f"⚠️ Invoice file '{display_name}' is missing from storage. "
            "The claim record is preserved; ask the employee to re-submit the document if needed."
        )
        return

    ext = file_path.suffix.lower()

    st.markdown(
        f'<div class="invoice-meta-banner"><span>📎 <strong>Document:</strong> {escape(display_name)}</span>'
        f'<span>📦 <strong>Size:</strong> {file_path.stat().st_size / 1024:.1f} KB</span></div>',
        unsafe_allow_html=True,
    )

    file_bytes = file_path.read_bytes()

    if ext in [".jpg", ".jpeg", ".png"]:
        _fmt, error = _open_image_safely(file_bytes)
        if error:
            st.warning(f"⚠️ The invoice image could not be displayed ({error}) You can still download the file.")
        else:
            st.image(file_bytes, caption=f"Receipt Preview: {display_name}", width="stretch")
        st.download_button(
            label="⬇️ Download Invoice Image",
            data=file_bytes,
            file_name=display_name,
            mime=mime_type or ("image/png" if ext == ".png" else "image/jpeg"),
            width="stretch",
        )
    elif ext == ".pdf":
        st.info("📄 PDF Invoice Document Attached")
        st.download_button(
            label="⬇️ Download Invoice PDF",
            data=file_bytes,
            file_name=display_name,
            mime="application/pdf",
            width="stretch",
        )
    else:
        st.download_button(
            label="⬇️ Download Attached Receipt",
            data=file_bytes,
            file_name=display_name,
            width="stretch",
        )


def render_claim_invoice(user: Dict[str, Any], claim_id: int) -> None:
    """Show a submitted claim's invoice after a server-side authorization check
    (admins: any claim; employees: their own claims only)."""
    try:
        invoice = get_authorized_invoice(user.get("id"), claim_id)
    except AuthorizationError as exc:
        st.error(f"⛔ Invoice not available: {exc}")
        return
    render_invoice_preview(
        stored_filename=invoice["invoice_path"],
        original_name=invoice["invoice_filename"],
        mime_type=invoice["invoice_mime_type"],
    )


def cleanup_orphaned_uploads(
    max_age_hours: float = ORPHAN_UPLOAD_MAX_AGE_HOURS,
    uploads_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[str]:
    """
    Delete abandoned temporary uploads: files whose name matches the generated upload
    pattern, that no claim references, and that are older than max_age_hours.
    Any other file (demo invoices, .gitkeep, user files) is never touched.
    Returns the removed filenames.
    """
    directory = Path(uploads_dir or UPLOADS_DIR)
    if not directory.is_dir():
        return []
    referenced = {
        r["invoice_path"] for r in execute_query("SELECT invoice_path FROM expense_claims", db_path=db_path)
    }
    cutoff = time.time() - max_age_hours * 3600
    removed = []
    for path in directory.iterdir():
        if (path.is_file() and _GENERATED_NAME.match(path.name)
                and path.name not in referenced and path.stat().st_mtime < cutoff):
            try:
                path.unlink()
                removed.append(path.name)
            except OSError:
                pass
    return removed
