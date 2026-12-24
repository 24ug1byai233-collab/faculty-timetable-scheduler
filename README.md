# AI-Based Faculty Timetable Optimizer

A Streamlit application for the 5th Semester Artificial Intelligence and Machine
Learning timetable. It uses a genetic algorithm, tracks faculty workloads, and
saves the college records locally.

## Features

- Dashboard for faculty, subjects, classes, rooms, and timetable statistics.
- Add, edit, and delete faculty, subject, and classroom records.
- Offer a subject to multiple class sections from one subject record; weekly
  lecture requirements are applied to each selected section.
- Faculty qualifications, maximum workload, and optional slot availability.
- Class enrollment is matched against classroom capacity.
- Fixed or automatic assignment to qualified faculty.
- Genetic algorithm scheduling for Monday through Saturday with seven available
  periods per day, tea and lunch breaks, and continuous two-period lab sessions.
- Morning-first, gap-free section schedules are capped at six periods per day
  and can finish early.
- No repeated subject for a section on the same day.
- No theory, lab, or mini-project class on Saturday; project/activity sessions
  remain eligible for Saturday.
- A four-period minimum faculty workload target, enforced by the current AIML
  plan.
- Hard checks for faculty, room, and class clashes, availability, workloads, and
  suitable laboratory rooms.
- Timetables for Sections A-F by class, faculty, and room.
- Faculty timetables use the same official college-style grid as student
  timetables.
- Fitness score, conflict diagnostics, detailed faculty workload dashboard,
  and print-friendly HTML/PDF/Excel exports.
- One-confirmation bulk controls to clear all subjects, all faculty, or both
  before starting a different timetable plan.
- Sample data is loaded automatically the first time the app starts.

## Run in VS Code (Python 3.12)

1. Open this `faculty-timetable-scheduler` folder in VS Code.
2. Select Python 3.12 using **Python: Select Interpreter**, then open
   **Terminal → New Terminal** and confirm the version:

   ```powershell
   python --version
   ```

   It should report Python 3.12.x. Create and activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Install dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

4. Start the dashboard:

   ```powershell
   python -m streamlit run app.py
   ```

5. Open the local URL printed in the terminal (usually
   `http://localhost:8501`).

## Admin access

The app requires both an admin username and ID number before showing any
dashboard pages. Set your own values in the same PowerShell terminal before
starting Streamlit:

```powershell
$env:DASHBOARD_USERNAME = "laxmiahirasang"
$env:DASHBOARD_ID_NUMBER = "17194"
python -m streamlit run app.py
```

Do not commit or share your ID number. These environment settings last for that
terminal session; to use them every time, add both variables to your Windows
user environment variables and restart VS Code. Each browser session must sign
in, and the sidebar's **Log out** button locks that session again. If either
value is not configured, the app stays locked.

To change the username or ID number, stop Streamlit with **Ctrl+C** in its
terminal, set the new values, and restart the app:

```powershell
$env:DASHBOARD_USERNAME = "your-new-admin-username"
$env:DASHBOARD_ID_NUMBER = "your-new-id-number"
python -m streamlit run app.py
```

This login uses identifiers rather than a password, so it is less secure than a
secret password. Use it only on a trusted local machine or network.

For permanent changes, update both environment variables in Windows user
environment variables, then restart VS Code and Streamlit.

The app creates `data/college_data.json` from `sample_data.json` on first run.
Your edits are saved there and remain available after restarting. The local
data file is intentionally excluded from version control.

## Sample demonstration

The bundled dataset contains the 5th Semester AIML Sections A-F, the faculty
assignments shown in the uploaded timetable references, subject codes and
credits, classroom/lab rooms, and section-specific classroom metadata.

Click **Generate timetable** and leave the default optimizer settings. The
expected result contains all section subject requirements with zero faculty,
room, or section clashes. Use the timetable view to switch between all
sections, class-wise, faculty-wise, and room-wise schedules. The workload page
displays assigned subjects, sections, theory periods, lab sessions, total load,
free periods, and conflicts.

The current AIML plan has a 4-period minimum workload. The generation page
allows the minimum and hard enforcement to be changed. Use the bulk-clear
controls in Faculty, Subjects, or Generate timetable when starting an entirely
different timetable plan.

To try a faculty availability constraint, edit a faculty member and select a
subset of available time slots. To test lab assignment, change a subject's
required room type to `Lab` and check that a lab is available before generating.

## Genetic algorithm in simple terms

Each timetable chromosome contains a slot, faculty, and room gene for every
scheduled event. Tournament selection chooses stronger schedules. One-point
crossover combines parent chromosomes, random-gene mutation explores alternate
assignments, and repair restores a legal chromosome. Fitness rewards compact
morning-first schedules, balanced faculty loads, and fair subject distribution.
The final result is checked by the hard-constraint validator; a deterministic
constraint-aware seed is used only when the evolutionary population needs a
legal fallback.

## Verify the modules

Run the focused tests from this folder:

```powershell
python -m unittest discover -s tests -v
```

The tests confirm that all weekly lecture requirements are placed without
clashes and that an impossible section load is rejected.
