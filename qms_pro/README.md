# QMS PRO — University Examination Management System

CET111 · Python desktop application · single file: `main.py`

A multi-role (Administrator / Doctor-Instructor / Student) examination platform built with
**Python 3, Tkinter/ttk, Canvas animations and SQLite3**. No web technologies and no third-party packages.

## Requirements

* Python **3.8 or newer** with Tkinter (included in the official python.org installers for Windows and macOS).
* No `pip install` is needed. There are no optional dependencies.
* Linux only: if Tkinter is missing, run `sudo apt install python3-tk`.

Check that Tkinter works:

```bash
python -m tkinter
```

## Run

1. Create a folder (for example `QMS_PRO`) and open it in Visual Studio Code (**File → Open Folder**).
2. Create a new file named `main.py` and paste the full source code into it, then save.
3. Open the VS Code terminal (**Terminal → New Terminal**) and run:

```bash
python main.py
```

On macOS/Linux use `python3 main.py` if `python` points to Python 2.

These are created automatically next to `main.py`:

| Path       | Purpose                                                |
|------------|--------------------------------------------------------|
| `qms.db`   | SQLite database (all users, exams, attempts, results)  |
| `exports/` | CSV/TXT reports and database backups                   |
| `qms.log`  | Technical log (errors, important actions)              |

## Default accounts

| Role          | Username  | Password       |
|---------------|-----------|----------------|
| Administrator | `Admin`   | `Admin12345`   |
| Student       | `Student` | `Student12345` |

There is no default Doctor/Instructor account. Sign in as the Administrator and create one in **Instructor Management**.

## Manual test checklist

1. First run: the splash screen initialises the database, then the login screen appears.
2. Sign in as **Admin**, open Instructor Management, click **Add Instructor** and create a doctor.
3. In Student Management, add a student; try Edit, Deactivate/Activate, Reset Password.
4. Sign out, then sign in as the doctor. Open **Create Examination**:
   * Step 1: title, course name and code. Step 2: duration, passing %, attempts, options.
   * Step 3: **Add All Shown** (15 seeded Python questions) or **New Question**.
   * Step 4: preview (toggle the answer key). Step 5: **Publish Examination**.
5. Sign out, then sign in as **Student**. Open Available Examinations, then **View & Start**, tick the agreement, and press **Start**.
   * Answer questions, use the navigator, **Mark for Review**, try keys 1–4 / ← →.
   * Switch to another window: a focus warning is recorded.
   * Close the exam window: answers are kept and the timer keeps running. Resume from Overview.
   * **Submit Examination**: you get a success animation, then the animated result.
6. Sign back in as the doctor. In Manual Grading, open the submission, award partial marks with a reason,
   set an overall score, restore the original, add feedback, and check **Adjustment History**.
7. Reports: pick the exam and export CSV and TXT files, then open the exports folder.
8. As Admin: Results & Grades → Grade Adjustment History, Activity Logs (filter and export), System Settings
   (leaderboard visibility, defaults, database backup).
9. Close and restart the app: all data persists. Attempts whose time expired while the app was closed are
   submitted automatically at start-up.

## Honest limitations

* This is a **local** application. Time comes from the computer clock and there is no trusted server time.
  Clock roll-backs while an exam is open are detected and logged, and the attempt's time keeps flowing based on a
  monotonic timer. A user with full control of the computer can still change the clock or the database file.
* Focus monitoring **detects and logs** when the exam window loses focus. Tkinter cannot prevent screenshots,
  second devices, OS tools or other outside help. Treat the logs as indicators for review, not proof.
