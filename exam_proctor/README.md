# ProctorIQ — Smart Exam Proctoring System

A full-stack, beginner-friendly exam proctoring application built with **Flask** (backend) and vanilla **HTML / CSS / JavaScript** (frontend), backed by **SQLite** via SQLAlchemy.

---

## Features

| Feature | Details |
|---|---|
| **Secure Login** | Username + password auth, session management |
| **Timer** | Server-authoritative countdown with 5-min urgency warning |
| **Fullscreen Mode** | Auto-requests fullscreen; exit is a violation |
| **Tab-Switch Detection** | Uses `visibilitychange` + `blur` events |
| **Webcam Monitoring** | Live feed via `getUserMedia`, shown in proctor panel |
| **Violation System** | Each infraction is logged to SQLite with timestamp |
| **Warning Overlays** | Queued warnings shown to the student on each violation |
| **Auto-Submit** | Exam submits automatically after 5 violations or time-out |
| **Anti-Copy** | Right-click, Ctrl+C, Ctrl+V, F12, PrintScreen all blocked |
| **Auto-Save** | Every selected answer is persisted immediately |
| **Result Page** | Animated score ring, pass/fail, violation summary |

---

## Folder Structure

```
exam_proctor/
├── app.py                  ← Flask app: routes, APIs, models
├── requirements.txt        ← Python dependencies
├── README.md
├── instance/
│   └── exam_proctor.db     ← SQLite database (auto-created)
├── templates/
│   ├── login.html          ← Login page
│   ├── exam.html           ← Exam page (references exam.js)
│   └── result.html         ← Results / score page
└── static/
    ├── css/
    │   ├── login.css
    │   ├── exam.css
    │   └── result.css
    └── js/
        └── exam.js         ← Full proctoring engine (10 sections, heavily commented)
```

---

## Quick Start

### 1. Install dependencies

```bash
cd exam_proctor
pip install -r requirements.txt
```

### 2. Run the app

```bash
python app.py
```

On first run, the database is created and three demo student accounts are seeded automatically.

### 3. Open in your browser

```
http://127.0.0.1:5000
```

### 4. Login with a demo account

| Username | Password |
|----------|----------|
| alice    | pass123  |
| bob      | pass123  |
| charlie  | pass123  |

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/login` | Authenticate student, create/resume session |
| POST | `/api/logout` | Clear session |
| GET  | `/api/questions` | Fetch questions (no answers) |
| GET  | `/api/session-status` | Time remaining, violations, submitted state |
| POST | `/api/violation` | Log a proctoring violation |
| POST | `/api/save-answer` | Persist a single answer |
| POST | `/api/submit` | Grade and finalise the exam |

---

## Configuration (in app.py)

```python
EXAM_DURATION_MINUTES = 30   # Total exam time
MAX_VIOLATIONS        = 5    # Auto-submit trigger
```

---

## How Proctoring Works (exam.js sections)

1. **Init** — Checks session, loads questions, starts webcam & fullscreen
2. **Rendering** — Draws question card, options, sidebar dots
3. **Timer** — Client countdown synced to server start time
4. **Webcam** — `getUserMedia` streams to `<video>` element; denial = violation
5. **Event Listeners** — `visibilitychange`, `blur`, `fullscreenchange`, `contextmenu`, `copy`, `keydown`
6. **Violations** — POST to `/api/violation`; server returns updated count + auto-submit flag
7. **Warnings** — Overlay with queue so multiple simultaneous violations don't stack
8. **Auto-Submit** — Triggered by server flag or timer reaching zero
9. **Submission** — POST answers to `/api/submit`; result stored in `sessionStorage`
10. **Auto-Save** — Each answer selection fires a background POST to `/api/save-answer`

---

## Security Notes (for production hardening)

- Hash passwords with `werkzeug.security` (bcrypt)
- Replace `app.secret_key` with an environment variable
- Add CSRF protection (`flask-wtf`)
- Rate-limit the login endpoint
- Move questions to the database
- Use HTTPS (TLS)
