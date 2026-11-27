# QMS PRO 2.0 — University Examination Management System

CET111 graduation project · Python · Tkinter desktop client · FastAPI server · SQLite / PostgreSQL · Arabic & English

QMS PRO manages official university examinations end to end: administrators, instructors (doctors) and
students; courses and enrolment; importing examinations from PDF or pasted text; **instructor-defined answer
keys**; multiple examination forms; instant automatic grading; manual grading of written answers; results,
reports and audit logs.

Everything runs **locally with Python** — no AI service, no API key, no internet connection is needed for the
examination workflow.

---

## 1. Architecture

```
 Desktop client (Tkinter, main.py)            Central server (server.py)
 ┌──────────────────────────────┐   HTTPS/   ┌──────────────────────────────────┐
 │ screens (qms/ui_app.py)      │   HTTP     │ FastAPI (qms/server.py)          │
 │ widgets (qms/ui_kit.py)      │──────────▶ │  token sessions, rate limiting,   │
 │ RemoteServices (qms/rpc.py)  │   JSON     │  whitelisted RPC (qms/rpc.py)     │
 └──────────────────────────────┘            │ Services = business rules         │
         │ local mode                        │  (qms/services.py): roles, course │
         ▼                                   │  isolation, grading, forms ...    │
 Services + SQLite on this computer          │ Database (qms/db.py)              │
                                             │  PostgreSQL (recommended) / SQLite│
                                             └──────────────────────────────────┘
```

* **Server mode (multi-device, production):** one `server.py` with a central PostgreSQL database; every
  student and instructor computer runs `main.py --server URL`. Authentication, permissions, course isolation,
  the exam clock and grading all run on the server. The client never chooses whose identity a call runs
  under — the server injects the signed-in user from the session token.
* **Local mode (single computer / demo):** the same services run in-process with a SQLite file.
  Separate local installations do **not** share data; use server mode for that.

| Module | Purpose |
|---|---|
| `qms/core.py` | configuration (`.env`), helpers, password hashing (PBKDF2-SHA256) |
| `qms/db.py` | schema v2, SQLite/PostgreSQL adapter, safe migrations, automatic backups |
| `qms/services.py` | all business logic with backend permission checks |
| `qms/importer.py` | PDF extraction (PyMuPDF/pdfplumber/pypdf), local OCR (Tesseract), question parser |
| `qms/reports.py` | CSV, Excel (openpyxl) and PDF (ReportLab, Arabic) reports |
| `qms/i18n.py`, `qms/translations_ar.py` | English/Arabic localisation, RTL helpers, Arabic shaping |
| `qms/server.py`, `qms/rpc.py` | REST server and the client bridge |
| `qms/msauth.py` | optional Microsoft Entra ID sign-in (experimental) |
| `qms/seed.py` | the repeatable demo environment |
| `tests/` | automated tests (pytest) |

## 2. Requirements and installation

* Python **3.9 or newer** (developed and tested with 3.12) with Tkinter (included in the python.org installers for Windows and macOS;
  Ubuntu/Debian: `sudo apt install python3-tk`).

```bash
cd qms_pro
python -m venv .venv
```

Activate it (Windows: `.venv\Scripts\activate`, macOS/Linux: `source .venv/bin/activate`), then:

```bash
pip install -r requirements.txt
```

The desktop client starts even without these packages; each feature that needs one (PDF import, OCR,
Excel/PDF reports, server) explains what to install when it is used.

**Local OCR for scanned PDFs (optional).** Install the Tesseract program with Arabic data:
Windows — the installer from <https://github.com/UB-Mannheim/tesseract/wiki> (tick *Arabic*) and add it to `PATH`;
macOS — `brew install tesseract tesseract-lang`; Ubuntu — `sudo apt install tesseract-ocr tesseract-ocr-ara`.
Without Tesseract, selectable-text PDFs and pasted text still work; scanned pages are reported, never skipped.

## 3. Running

| What | Command |
|---|---|
| Desktop app, local database | `python main.py` |
| Demo environment (sample courses, exams, results) | `python main.py --demo` |
| Central server | `python server.py --host 0.0.0.0 --port 8000` |
| Demo server | `python server.py --demo --host 0.0.0.0 --port 8000` |
| Client connected to the server | `python main.py --server http://SERVER-IP:8000` |
| Create / migrate the database only | `python main.py --init-db` |

The server address can also be set on the login screen (**Connection**). The language button (العربية / English)
is on the login screen and in the top bar.

**PostgreSQL (server mode).** Create a database and user, then put the URL in `.env` (see `.env.example`):

```bash
sudo -u postgres psql -c "CREATE USER qms_user WITH PASSWORD 'change-me';"
```

```bash
sudo -u postgres createdb -O qms_user qms
```

```
QMS_DATABASE_URL=postgresql://qms_user:change-me@localhost:5432/qms
```

The schema is created automatically on first start. Put the server behind HTTPS (e.g. a reverse proxy) when it
is reachable outside a trusted campus network.

**Database initialisation and migration.** `qms.db` (local) is created on first start. Opening a QMS PRO 1.x
database upgrades it to schema v2 automatically after copying it to `backups/qms_before_v2_migration_*.db`:
questions get an options table, existing exams are placed into courses, students are enrolled from their
assignments/attempts, and all results, grades and the grade-adjustment history are kept. The original
single-file v1 program is preserved in git history (commit `1163af5`).

## 4. Accounts

| Environment | Role | Username | Password |
|---|---|---|---|
| Normal (`qms.db`) | Administrator | `Admin` | `Admin12345` |
| Normal | Student | `Student` | `Student12345` |
| Demo (`--demo`) | Administrator | `demo.admin` | `Demo12345` |
| Demo | Instructor A — CS101 | `dr.ahmed` | `Demo12345` |
| Demo | Instructor B — IS210 (Arabic course) | `dr.sara` | `Demo12345` |
| Demo | Student A — CS101 + IS210 | `student.omar` | `Demo12345` |
| Demo | Student B — CS101 only | `student.layla` | `Demo12345` |

There is no default instructor in the normal environment: the administrator creates instructors, courses and
enrolments. Change the default passwords immediately in a real deployment. Demo data lives in a separate
`qms_demo.db`, is flagged as demo data and the interface shows a *DEMO ENVIRONMENT* banner.

## 5. The main workflow

1. **Administrator:** create courses, instructors and students (or import students from CSV —
   `samples/students_sample.csv`), assign instructors to courses, enrol students.
2. **Instructor → Import Examination:** choose an assigned course, then paste the text or upload a PDF
   (`samples/` has English and Arabic examples) and press **Analyze Examination / تحليل الامتحان**.
3. The local parser segments the text into questions (numbering such as `1.`, `Q1:`, `Question 1`, `(1)`, `١.`,
   `س1:`; options `A)`, `a.`, `(A)`, inline options, `أ)` `ب)` `ج)` `د)`; True/False and صح/خطأ; sections;
   marks such as `(2 marks)` / `(٣ درجات)`; page numbers). Ambiguities are flagged with a confidence score; lines it
   cannot place are kept under **Unassigned text**.
4. **Answer Key Review:** open each question, correct the extraction, choose the type, set the marks and
   **select the correct answer yourself** (radio for one answer, check boxes for several, True/False, accepted
   answers for short questions; essays need no key), then **Save & Verify**. Until then the question shows
   *"Correct answer not configured." / "لم يتم تحديد الإجابة الصحيحة."*. An answer key stated in the source
   is only shown as a suggestion — it is never applied automatically.
5. **Approve Question Pool → Create Examination from Pool**: settings, result visibility, then **Forms**:
   *same questions in different order* or *different questions from the pool* (balanced by difficulty/topic/
   section, equal total marks). Preview every form, compare the answer keys, regenerate, then **Approve All Forms**.
6. **Publish.** Forms are assigned to every enrolled student (balanced or random); manual reassignment is
   possible until the student starts. The form never changes after the attempt starts.
7. **Student:** starts the examination, answers (multiple choice, several answers, True/False, short and essay),
   submits — objective questions are graded instantly with the key of the student's own form and the result
   screen shows score, percentage, pass/fail, correct/incorrect/unanswered counts, form and time. With written
   answers the result is clearly marked **provisional** until they are graded.
8. **Instructor → Manual Grading:** award marks and comments for written answers; the final result is
   recalculated and the change is recorded in the audit history. Overall overrides and "restore original
   automatic marks" are also audited.

## Single-file edition

`standalone/main.py` contains the whole application (every module of `qms/` plus the server) in one file, for
direct download. Put it in an empty folder and run it — the database, exports and logs are created next to it:

| What | Command |
|---|---|
| Desktop app | `python main.py` |
| Demo environment | `python main.py --demo` |
| Central server | `python main.py --serve --host 0.0.0.0 --port 8000` |
| Client of a server | `python main.py --server http://SERVER-IP:8000` |

It starts with the Python standard library only; install `requirements.txt` for PDF import, OCR, Excel/PDF
reports, Arabic shaping on Linux and the server. It is generated with `python tools/bundle.py` — edit `qms/`, not
the generated file. The full test suite also passes when run against the single file.

## 6. Tests

```bash
python -m pytest tests -q
```

* Service tests run on SQLite; set `QMS_TEST_PG_URL=postgresql://user:pass@localhost/qms_test` to run them on
  PostgreSQL as well (the test database's `public` schema is recreated).
* `tests/test_ui_smoke.py` drives the real desktop windows in English and Arabic; it needs a display
  (Linux CI: `xvfb-run -a python -m pytest tests/test_ui_smoke.py`).
* Translation maintenance: edit `tools/ar_source.py`, then
  `python tools/extract_strings.py` and `python tools/build_translations.py`.

## 7. Microsoft Entra ID (optional, experimental)

Normal username/password login always works and never depends on Microsoft.

* **Demo:** inside the demo environment the login screen offers *Sign in with Microsoft (DEMO ONLY —
  simulated)*. It contacts no Microsoft server, is not authentication, and only signs in demo accounts.
* **Real:** after university approval, register a *public client* application (redirect URI
  `http://localhost`) and set `MS_TENANT_ID`, `MS_CLIENT_ID` (and optionally `MS_ALLOWED_DOMAIN`). The client
  signs in with MSAL; the ID token is verified (signature, audience, issuer, expiry) and mapped by email to an
  **existing** account — accounts are never created automatically. No secret is stored. This path is
  implemented but has **not** been tested against a real tenant.

## 8. Security summary

PBKDF2-SHA256 password hashing with per-user salt; temporary lockout after 5 failed logins and login rate
limiting on the server; opaque session tokens stored only as SHA-256 hashes; every service method checks the
role, course assignment/enrolment and ownership on the backend; parameterised SQL; whitelisted server methods;
answer keys are never sent to students before the configured release; file type/size checks for uploads
(PDF only, 25 MB by default); CSV formula-injection protection; transactions for grading and submissions;
duplicate-submission prevention; complete activity log.

## 9. Honest limitations

* **Examination integrity:** focus monitoring detects and logs when the examination window loses focus and
  shuffling/forms reduce copying, but a desktop application cannot prevent screenshots, a second device,
  operating-system tools or other outside help. Treat focus events as indicators for review.
* **Time:** in server mode the server clock is authoritative. In local mode the computer clock is used; clock
  roll-backs during an open examination are detected and logged, but a user with full control of the computer
  could still manipulate the clock or database file.
* **Parsing:** the extractor is rule-based, not human-level understanding. Unusual layouts (multi-column pages,
  tables, images, handwritten scans) need correction in the review screen. Mathematical notation is kept as
  plain text. OCR quality depends on the scan.
* **Arabic in Tkinter on Linux:** Tk on Linux does not shape Arabic, so QMS PRO reshapes Arabic for display
  (arabic-reshaper + python-bidi). Labels, tables and buttons display correctly; text *while being edited* in an
  entry box can appear unjoined on Linux. Windows and macOS shape Arabic natively (see *Arabic text rendering*
  in Preferences if letters look reversed). Plain-text (TXT) reports are English; CSV, Excel and PDF reports
  follow the user's language.
* **Server scale:** requests are processed one at a time per server process — ample for a faculty, not tuned for
  thousands of simultaneous users.
