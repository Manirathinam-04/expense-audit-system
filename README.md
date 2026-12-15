# AuditFlow AI - Intelligent Employee Expense Reimbursement Audit System

> **Phase 1 – Foundation Development**  
> *Modular Full-Stack Enterprise Reimbursement System built with Streamlit, SQLite, Pandas, and Custom Enterprise CSS.*

---

## 📌 Project Overview

AuditFlow AI is an enterprise expense reimbursement governance and auditing platform. It is architected to eliminate fraudulent claims, streamline organizational approvals, and automate corporate compliance.

In **Phase 1 (Foundation Development)**, the core operational platform is established:
- **Clean modular architecture** separating data, authentication, domain modules, and styling.
- **SQLite Relational Database** with foreign keys, constraint checks, and automatic indexing.
- **Secure Authentication & RBAC** with bcrypt hashing, active session management, and role-based permissions.
- **Administrative Command Center** for executive KPI metrics, claim audit decision queues, and workforce governance.
- **Employee Self-Service Portal** with remaining budget tracking, claim history, and new expense filing.
- **Multi-Format Receipt Ingestion Engine** supporting JPG, PNG, and PDF validation and secure storage.

*(Note: Multi-Agent LLM reasoning is scheduled for Phase 2. Tesseract OCR extraction and document validation are live: see [OCR & Document Validation](#-ocr--document-validation).)*

---

## 🏗️ Architecture & Project Structure

```text
expense_audit_system/
│
├── app.py                     # Streamlit application controller & route dispatcher
├── config.py                  # Central configuration, file limits, paths, and constants
├── requirements.txt           # Python dependency specification
├── README.md                  # System manual and documentation
│
├── database/
│   ├── db_connection.py       # Thread-safe SQLite connection pool, query helpers, and init
│   ├── models.py              # Domain data layer (Users, Employees, Claims, ActivityLogs)
│   └── schema.sql             # Relational DDL schema with foreign keys and indices
│
├── authentication/
│   ├── auth_service.py        # Password hashing (bcrypt), login validation, and registration
│   └── login.py               # Enterprise dual-tab login & self-registration UI
│
├── admin/                         # Root-level facade for admin features
├── employee/                      # Root-level facade for employee features
│
├── modules/                       # Domain-separated feature modules
│   ├── admin/                     # Administrator domain
│   │   ├── admin_dashboard.py     # Executive KPI cards, claim review queue, audit logs
│   │   ├── employee_management.py # Workforce directory, employee onboarding, budget & status
│   │   └── budget_management.py   # Monthly department & workforce budget allocation & oversight
│   ├── employee/                  # Employee self-service domain
│   │   ├── employee_dashboard.py  # Welcome section, budget usage, history, claim submission
│   │   ├── home_upload.py         # Invoice and receipt upload workflow
│   │   ├── extracted_details.py   # Receipt extraction review & confirmation
│   │   └── claim_history.py       # Personal claim records & reimbursement status tracking
│   └── common/                    # Shared infrastructure & views
│       ├── ui.py                  # Enterprise UI components, banners, KPI cards, status pills
│       ├── invoice_upload.py      # Receipt validation (size, MIME, headers) & secure storage
│       ├── dashboard_view.py      # Unified role-aware dashboard entry controller
│       ├── audit_results.py       # 4-agent verification checks & admin decision queue
│       └── settings_view.py       # Profile management and application configuration
│
├── assets/
│   └── style.css              # Bespoke Navy Blue (#0F172A) & Emerald Green (#10B981) styling
│
├── uploads/                   # Secure storage repository for uploaded invoice receipts
│
└── tests/
    ├── conftest.py            # Temporary isolated database fixtures
    ├── test_database.py       # DB initialization, DDL schemas, and foreign keys
    ├── test_auth.py           # Authentication, bcrypt, registration, and RBAC
    ├── test_employee_management.py # Onboarding, updates, budgets, active/deactive
    └── test_claims_and_invoices.py # Receipts validation, storage, and claim lifecycle
```

---

## 🔑 Initial Credentials (Local Development & Testing)

No passwords are hard-coded. The initial accounts are created **only when the database is first
created** and take their passwords from environment variables:

| Variable | Purpose |
|---|---|
| `ADMIN_PASSWORD` | Password for the seeded `admin` account (role `Admin`) |
| `DEMO_EMPLOYEE_PASSWORD` | Password for the demo employee `john.doe` (role `Employee`, ₹3,500 monthly budget) |
| `SEED_DEMO_DATA` | `1` (default) seeds the demo employee and two sample claims; `0` disables it |

```powershell
$env:ADMIN_PASSWORD = "<choose a strong password>"
$env:DEMO_EMPLOYEE_PASSWORD = "<choose a strong password>"
streamlit run expense_audit_system/app.py
```

If a variable is not set, a random strong password is generated and printed **once** to the
server console. Passwords must have at least 8 characters with upper- and lower-case letters,
a digit and a symbol. An existing database keeps its current accounts and passwords.

*You can also create custom employee profiles anytime using the **Create Account** tab on the login card.*

### Data maintenance (controlled corrections)

```bash
python -m database.maintenance --check                 # read-only consistency report
python -m database.maintenance --fix-currency          # legacy USD claim rows -> INR
python -m database.maintenance --create-demo-invoices  # missing sample PDFs for demo claims
python -m database.maintenance --reconcile EMP-1001    # balance = budget - approved claims
```

Every write action stores a backup in `database/backups/` first and is recorded in the activity log.

---

## ⚙️ Installation & Setup

### 1. Prerequisites
- Python 3.10 to 3.12 (Recommended: Python 3.12)
- `pip` or `uv` package manager
- [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) 4 or newer, and [Poppler](https://github.com/oschwartz10612/poppler-windows) for PDF uploads. Both are auto-detected; set `TESSERACT_CMD` and `POPPLER_PATH` if they are installed elsewhere. **Without Tesseract, invoice uploads are refused**, because a document that cannot be read cannot be validated.

### 2. Virtual Environment Setup

Using standard Python `venv`:
```bash
# Navigate to the workspace root
cd "d:\Portfolio\Final Year project"

# Create virtual environment
python -m venv .venv

# Activate virtual environment
# On Windows (PowerShell):
.venv\Scripts\Activate.ps1
# On Windows (CMD):
.venv\Scripts\activate.bat
# On Linux/macOS:
source .venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r expense_audit_system/requirements.txt
```

---

## 🚀 Running the Application

Launch the Streamlit web dashboard:
```bash
# Option 1: Directly run from workspace root
streamlit run expense_audit_system/app.py

# Option 2: Navigate into the module directory
cd expense_audit_system
streamlit run app.py
```

Open your browser at `http://localhost:8501`.

---

## 🧪 Running Automated Tests

Run the full automated test suite (database, authentication, RBAC, employee governance, invoice storage, OCR on real sample documents, and audit workflows):

```bash
# Run pytest with verbose output
pytest expense_audit_system/tests -v
```

`tests/test_browser_workflow.py` starts a real Streamlit server and drives it with Chrome through Playwright, against a throwaway database and uploads folder. It needs Google Chrome installed, and is skipped if the `playwright` package is missing. Set `E2E_SCREENSHOT_DIR` to keep its screenshots.

---

## 📋 Completed Features (Phase 1 Foundation)

1. **Modular Architecture**: Clean separation of database, auth, UI components, and domain business logic.
2. **SQLite Database Layer**:
   - `users`: User identity, hashed passwords, roles (`admin`, `employee`), and activation status.
   - `employees`: Organizational profiles, employee codes (`EMP-XXXX`), departments, designations, and budgets.
   - `expense_claims`: Sequential references (`CLM-YYYYMM-XXXX`), amounts, categories, dates, receipts, and approval states.
   - `activity_logs`: Immutable chronological audit logs for all logins, submissions, approvals, and budget updates.
3. **Authentication & RBAC**:
   - Industry-standard `bcrypt` password hashing with salts.
   - Session state management with role protection.
   - Employee self-registration and administrative employee onboarding.
   - Status checks ensuring deactivated users cannot log in or submit claims.
4. **Admin Dashboard**:
   - Real-time KPI statistics (Total Employees, Total Claims, Pending, Approved, Rejected, Disbursed amounts).
   - Claim review terminal with receipt preview, employee budget comparison, and decision action buttons (Approve / Reject / Mark Pending) with documented remarks.
   - Audit trail viewer.
5. **Employee Dashboard**:
   - Personalized welcome banner with real-time budget progress bar.
   - Individual claim metrics (Submitted, Pending, Approved, Rejected).
   - Filterable expense history table with receipt preview.
   - Expense claim submission form with instant input and file validation.
6. **Employee Governance**:
   - Workforce directory with search and department filtering.
   - Onboard new employees with automated code generation.
   - Edit profiles (department, designation, phone).
   - Adjust monthly budgets and balances.
   - Activate / Deactivate employee accounts.
7. **Invoice Upload Engine**:
   - Allowed formats: JPG, JPEG, PNG, PDF.
   - File size validation (up to 10MB limit).
   - Integrity and header inspection (Pillow verification for images; `%PDF-` header check for PDFs).
   - Secure filename hashing to eliminate collision and path-traversal attacks.
8. **Enterprise UI/UX Design**:
   - Bespoke Deep Navy Blue (`#0F172A`) and Emerald Green (`#10B981`) color scheme.
   - Custom cards, pills, status badges, progress bars, and tabs.
   - Clean professional typography with no default Streamlit clutter.

---

## 🔎 OCR & Document Validation

1. **Start Audit** saves the file and runs Tesseract (`modules/common/ocr_service.py`): the page is upscaled, ruled lines are removed, and further passes run only if a field is still missing.
2. The text is classified (`modules/common/document_validator.py`). Only a document positively identified as an invoice continues. ID cards, browser screenshots, unrelated or unreadable documents, and any OCR failure are refused: the file is deleted and no claim or draft exists.
3. The form is pre-filled. A value OCR could not read stays **empty** for the employee to enter. Nothing defaults to today's date, a category or a currency.
4. **Run Audit** persists the claim with OCR status, confidence, raw text and, in `extracted_fields_json`, the extracted values, per-field source line and confidence, and whether each field was extracted, corrected or typed.
5. **Admin Review** shows only that persisted evidence and never runs OCR. The 90-day rule uses the date **printed on the invoice**, even if the employee entered a different date.

Invalid documents are refused at three layers: the upload screen, `submit_expense_claim` (which fails closed without genuine OCR evidence), and a SQLite trigger.

---

## 🔮 Scope for Phase 2 (Upcoming Target)

- [ ] **Multi-Agent Technology**:
  - LLM Orchestrator Agent
  - Policy & Compliance Verification Agent
  - Anomaly & Duplicate Detection Agent
- [ ] **OCR Engine**:
  - Extraction of tax IDs and line items from receipts
- [ ] **Notifications & Reporting**:
  - Email notification triggers on claim approval/rejection
  - PDF/Excel corporate reimbursement summary reports

