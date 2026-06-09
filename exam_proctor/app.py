"""
Smart Exam Proctoring System - Flask Backend
============================================
Main application file that sets up routes, database, and APIs.
"""

from flask import Flask, request, jsonify, render_template, session, redirect
from sqlalchemy import func, inspect, text
from datetime import datetime, timedelta, timezone
from werkzeug.security import generate_password_hash, check_password_hash
from pathlib import Path
import sys
import os
import json
import base64

try:
    import cv2
except ImportError:  # pragma: no cover - optional dependency for local proctoring
    cv2 = None

try:
    from mtcnn import MTCNN
except ImportError:  # pragma: no cover - optional dependency for local proctoring
    MTCNN = None

try:
    import librosa
except ImportError:  # pragma: no cover - optional dependency for local proctoring
    librosa = None

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional dependency for local proctoring
    np = None

try:
    from deepface import DeepFace
except ImportError:  # pragma: no cover - optional dependency for local proctoring
    DeepFace = None

from exam_proctor.database import init_db as initialize_database
from exam_proctor.extensions import db
from exam_proctor.models import Admin, Classroom, ExamSession, Question, Student, StudentAnswer, Violation
from exam_proctor.proctoring import (
    IMPORTANT_VIOLATIONS,
    VIOLATION_LABELS,
    get_active_exam_session,
    normalize_violation_type,
)
from exam_proctor.questions import QUESTIONS

# Force UTF-8 for stdout to prevent DeepFace from crashing on emojis
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

# â”€â”€â”€ App Setup â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
app = Flask(__name__)
app.secret_key = os.environ.get("EXAM_PROCTOR_SECRET", "exam_proctor_secret_key_2024")  # Change in production!
# Use the instance folder for the SQLite database by default, or respect DATABASE_URL if provided.
os.makedirs(app.instance_path, exist_ok=True)
instance_db_path = Path(app.instance_path) / "exam_proctor.db"
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL") or f"sqlite:///{instance_db_path.as_posix()}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=3)

db.init_app(app)


# Shared exam settings

EXAM_DURATION_MINUTES = 30   # Total exam time allowed


def parse_question_options(question):
    """Return decoded options for a question, matching the old empty-list fallback."""
    try:
        return json.loads(question.options)
    except Exception:
        return []


def questions_for_session_answers(exam_session, saved_answers):
    assigned_ids = saved_answers.get("_assigned_ids", [])
    if assigned_ids:
        return Question.query.filter(Question.id.in_(assigned_ids)).all()
    if exam_session.subject:
        return Question.query.filter_by(subject=exam_session.subject).order_by(Question.id).all()
    return Question.query.order_by(Question.id).all()


@app.route("/")
def index():
    """Redirect to login page."""
    return render_template("login.html")

@app.route("/register")
def register_page():
    """Show the student registration page."""
    return render_template("register.html")

@app.route("/dashboard")
@app.route("/student/dashboard")
def student_dashboard():
    """Show the student dashboard before the exam begins."""
    if "student_id" not in session:
        return redirect("/")
    
    # Get dynamic subjects from DB
    subjects = [s[0] for s in db.session.query(Question.subject).distinct().all()]
    return render_template("dashboard.html", subjects=subjects)

@app.route("/student-details")
def student_details_page():
    """Show the current student's profile and session history."""
    if "student_id" not in session:
        return redirect("/")
    return render_template("student_details.html")
@app.route("/exam")
def exam_page():
    """Serve the exam HTML page (auth check happens via API calls)."""
    return render_template("exam.html")

@app.route("/result")
def result_page():
    """Show the result/submission confirmation page."""
    return render_template("result.html")

@app.route("/admin-login")
def admin_login_page():
    """Show the admin login page."""
    return render_template("admin_login.html")

@app.route("/admin-dashboard")
def admin_dashboard_page():
    """Show the admin dashboard with all exam statistics."""
    if "admin_id" not in session:
        return redirect("/admin-login")
    return render_template("admin_dashboard.html")

@app.route("/admin-questions")
def admin_questions_page():
    """Show the admin question management page."""
    if "admin_id" not in session:
        return redirect("/admin-login")
    return render_template("admin_questions.html")


@app.route("/admin/database")
def admin_database_page():
    """Show a rich database interface for admins with questions and student details."""
    if "admin_id" not in session:
        return redirect("/admin-login")
    if not session.get("is_director"):
        return "Access Denied: Director privileges required.", 403

    inspector = inspect(db.engine)
    tables = inspector.get_table_names()
    selected_table = request.args.get("table", tables[0] if tables else "")

    columns = []
    rows = []
    row_count = 0

    if selected_table and selected_table in tables:
        columns = [col["name"] for col in inspector.get_columns(selected_table)]
        count_result = db.session.execute(text(f'SELECT COUNT(*) AS row_count FROM "{selected_table}"')).scalar_one()
        row_count = int(count_result or 0)
        rows_result = db.session.execute(text(f'SELECT * FROM "{selected_table}" ORDER BY 1 DESC LIMIT 50')).mappings().all()
        rows = [dict(row) for row in rows_result]

    question_rows = []
    for question in Question.query.order_by(Question.id).all():
        question_rows.append(
            {
                "id": question.id,
                "subject": question.subject or "General",
                "text": question.text,
                "options": " | ".join(parse_question_options(question)),
                "correct": question.correct,
            }
        )

    student_rows = []
    for student in Student.query.order_by(Student.id).all():
        student_rows.append(
            {
                "id": student.id,
                "name": student.name,
                "username": student.username,
                "classroom": student.classroom.name if student.classroom else "",
                "face_image": bool(student.face_image),
                "password": "••••••" if student.password else "",
            }
        )

    return render_template(
        "admin_database.html",
        tables=tables,
        selected_table=selected_table,
        columns=columns,
        rows=rows,
        row_count=row_count,
        questions=question_rows,
        students=student_rows,
    )


# â”€â”€â”€ API: Authentication â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.route("/api/login", methods=["POST"])
def login():
    """
    Authenticate a student.
    Expects JSON: { username, password }
    Returns: { success, student_name, session_id } or { error }
    """
    data     = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip().lower()
    password = str(data.get("password", "")).strip()

    student = Student.query.filter_by(username=username).first()
    if not student or not check_password_hash(student.password, password):
        return jsonify({"error": "Invalid username or password"}), 401

    # Check if student already has an active (unsubmitted) session
    active = ExamSession.query.filter_by(student_id=student.id, submitted=False).first()
    if active:
        # Resume the existing session
        session["student_id"]  = student.id
        session["session_id"]  = active.id
        session["student_name"] = student.name
        start_time = active.start_time
        if start_time and start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)
        elapsed = int((datetime.now(timezone.utc) - start_time).total_seconds()) // 60
        remaining = max(0, EXAM_DURATION_MINUTES - elapsed)
        return jsonify({
            "success": True,
            "student_name": student.name,
            "session_id": active.id,
            "resuming": True,
            "remaining_minutes": remaining,
        })

    # Create a new exam session
    new_session = ExamSession(student_id=student.id)
    db.session.add(new_session)
    db.session.commit()

    session["student_id"]   = student.id
    session["session_id"]   = new_session.id
    session["student_name"] = student.name

    return jsonify({
        "success": True,
        "student_name": student.name,
        "session_id": new_session.id,
        "resuming": False,
        "remaining_minutes": EXAM_DURATION_MINUTES,
    })

@app.route("/api/register", methods=["POST"])
def register():
    """Register a new student account."""
    data     = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip().lower()
    password = str(data.get("password", "")).strip()
    name     = str(data.get("name", "")).strip()
    classroom_code = str(data.get("classroom_code", "")).strip()
    face_image = data.get("face_image", "")

    if not username or not password or not name:
        return jsonify({"error": "Name, username, and password are required."}), 400

    if Student.query.filter(func.lower(Student.username) == username).first() or Admin.query.filter(func.lower(Admin.username) == username).first():
        return jsonify({"error": "That username is already taken."}), 400

    if not face_image:
        return jsonify({"error": "Face image is required for registration."}), 400

    classroom = None
    if classroom_code:
        classroom = Classroom.query.filter_by(code=classroom_code).first()
        if not classroom:
            return jsonify({"error": f"Classroom code '{classroom_code}' not found."}), 404

    new_student = Student(
        username=username,
        password=generate_password_hash(password),
        name=name,
        classroom=classroom,
        face_image=face_image
    )
    db.session.add(new_student)
    db.session.commit()

    session["student_id"]   = new_student.id
    session["student_name"] = new_student.name
    session["session_id"]   = None

    return jsonify({"success": True, "student_name": new_student.name, "message": "Registration successful. Please login."})


@app.route("/api/logout", methods=["POST"])
def logout():
    """Clear the student session."""
    session.clear()
    return jsonify({"success": True})


@app.route("/api/admin-login", methods=["POST"])
def admin_login():
    """
    Authenticate an admin.
    Expects JSON: { username, password }
    Returns: { success, admin_name } or { error }
    """
    data     = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip().lower()
    password = str(data.get("password", "")).strip()

    admin = Admin.query.filter(func.lower(Admin.username) == username).first()
    if not admin or not check_password_hash(admin.password, password):
        return jsonify({"error": "Invalid admin credentials"}), 401

    session["admin_id"]   = admin.id
    session["admin_name"] = admin.name
    session["is_director"] = admin.is_director

    return jsonify({
        "success": True,
        "admin_name": admin.name,
        "is_director": admin.is_director,
    })


@app.route("/api/admin/create-admin", methods=["POST"])
def admin_create_admin():
    """Allow an admin to create another admin account."""
    if session.get("admin_id") is None or not session.get("is_director", False):
        return jsonify({"error": "Not authorized. Only the Director can create admins."}), 401

    data     = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip().lower()
    password = str(data.get("password", "")).strip()
    name     = str(data.get("name", "")).strip()

    if not username or not password or not name:
        return jsonify({"error": "Name, username, and password are required."}), 400
    if Admin.query.filter(func.lower(Admin.username) == username).first() or Student.query.filter(func.lower(Student.username) == username).first():
        return jsonify({"error": "That username is already taken."}), 400

    new_admin = Admin(
        username=username,
        password=generate_password_hash(password),
        name=name,
    )
    db.session.add(new_admin)
    db.session.commit()

    return jsonify({"success": True, "admin_name": new_admin.name})


@app.route("/api/admin/classrooms", methods=["GET", "POST"])
def admin_classrooms():
    """Allow admins to list and create classrooms."""
    if session.get("admin_id") is None:
        return jsonify({"error": "Not authorized"}), 401

    if request.method == "GET":
        classrooms = Classroom.query.order_by(Classroom.name).all()
        return jsonify({
            "success": True,
            "classrooms": [
                {
                    "id": c.id,
                    "name": c.name,
                    "code": c.code,
                    "description": c.description,
                    "created_by": c.creator.name if c.creator else None,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                }
                for c in classrooms
            ],
        })

    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    code = str(data.get("code", "")).strip()
    description = str(data.get("description", "")).strip()

    if not name or not code:
        return jsonify({"error": "Classroom name and code are required."}), 400
    if Classroom.query.filter_by(code=code).first():
        return jsonify({"error": "Classroom code already exists."}), 400

    classroom = Classroom(
        name=name,
        code=code,
        description=description,
        created_by=session.get("admin_id"),
    )
    db.session.add(classroom)
    db.session.commit()

    return jsonify({"success": True, "classroom_id": classroom.id})


@app.route("/api/admin-logout", methods=["POST"])
def admin_logout():
    """Clear the admin session."""
    session.clear()
    return jsonify({"success": True})


@app.route("/api/admin/questions", methods=["POST"])
def admin_create_question():
    """Create a new question (admin only).
    Expects JSON: { subject, text, options: [], correct }
    """
    if "admin_id" not in session:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    subj = data.get("subject")
    text = data.get("text")
    options = data.get("options") or []
    correct = data.get("correct", 0)
    if not text or not isinstance(options, list) or len(options) < 2:
        return jsonify({"error": "Invalid question payload"}), 400
    q = Question(subject=subj, text=text, options=json.dumps(options), correct=int(correct))
    db.session.add(q)
    db.session.commit()
    return jsonify({"success": True, "question_id": q.id})


@app.route("/api/admin/questions/<int:qid>", methods=["PUT"])
def admin_update_question(qid):
    """Update an existing question (admin only)."""
    if "admin_id" not in session:
        return jsonify({"error": "Not authenticated"}), 401
    q = db.session.get(Question, qid)
    if not q:
        return jsonify({"error": "Question not found"}), 404
    data = request.get_json(silent=True) or {}
    subj = data.get("subject")
    text = data.get("text")
    options = data.get("options")
    correct = data.get("correct")
    if text is not None:
        q.text = text
    if subj is not None:
        q.subject = subj
    if isinstance(options, list):
        q.options = json.dumps(options)
    if correct is not None:
        q.correct = int(correct)
    db.session.commit()
    return jsonify({"success": True})


@app.route("/api/admin/questions/<int:qid>", methods=["DELETE"])
def admin_delete_question(qid):
    """Delete a question and its answers (admin only)."""
    if "admin_id" not in session:
        return jsonify({"error": "Not authenticated"}), 401
    q = db.session.get(Question, qid)
    if not q:
        return jsonify({"error": "Question not found"}), 404
    # delete student answers referencing this question
    StudentAnswer.query.filter_by(question_id=qid).delete()
    db.session.delete(q)
    db.session.commit()
    return jsonify({"success": True})
@app.route("/api/admin/recent-violations", methods=["GET"])
def admin_recent_violations():
    """Return the 50 most recent confirmed violations."""
    admin_id = session.get("admin_id")
    if not admin_id:
        return jsonify({"error": "Not authenticated"}), 401
        
    is_director = session.get("is_director", False)
    if is_director:
        violations = Violation.query.order_by(Violation.timestamp.desc()).limit(50).all()
    else:
        classroom_ids = [c.id for c in Classroom.query.filter_by(created_by=admin_id).all()]
        student_ids = [s.id for s in Student.query.filter(Student.classroom_id.in_(classroom_ids)).all()]
        session_ids = [s.id for s in ExamSession.query.filter(ExamSession.student_id.in_(student_ids)).all()]
        violations = Violation.query.filter(Violation.session_id.in_(session_ids)).order_by(Violation.timestamp.desc()).limit(50).all()
    results = []
    for v in violations:
        session_obj = db.session.get(ExamSession, v.session_id)
        student_name = "Unknown"
        if session_obj:
            student = db.session.get(Student, session_obj.student_id)
            if student:
                student_name = student.name
                
        results.append({
            "id": v.id,
            "student_name": student_name,
            "type": v.type,
            "label": VIOLATION_LABELS.get(v.type, v.type.replace("_", " ").title()),
            "details": v.details,
            "confidence": v.confidence,
            "timestamp": v.timestamp.replace(tzinfo=timezone.utc).isoformat() if v.timestamp else None,
            "has_image": bool(v.image_data)
        })
    return jsonify({"violations": results})

@app.route("/api/admin/violation-image/<int:violation_id>", methods=["GET"])
def admin_violation_image(violation_id):
    """Return the raw image data for a violation snapshot."""
    if not session.get("admin_id"):
        return jsonify({"error": "Not authenticated"}), 401
    v = db.session.get(Violation, violation_id)
    if not v or not v.image_data:
        return "No image", 404

    img_data_str = v.image_data
    if "," in img_data_str:
        img_data_str = img_data_str.split(",")[1]

    import base64
    from io import BytesIO
    from flask import send_file
    try:
        img_bytes = base64.b64decode(img_data_str)
        return send_file(BytesIO(img_bytes), mimetype='image/jpeg')
    except Exception as e:
        return "Invalid image data", 500

# â”€â”€â”€ API: Exam Data â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.route("/api/start-exam", methods=["POST"])
def start_exam():
    """
    Called when the user selects a subject and clicks 'Start Exam' on the dashboard.
    Updates the session with the chosen subject.
    """
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    data = request.get_json(silent=True) or {}
    subject = data.get("subject")
    
    if not subject:
        return jsonify({"error": "Subject is required"}), 400

    # If the user completed an exam and is trying to start a new one
    if exam_session.submitted:
        new_session = ExamSession(
            student_id=exam_session.student_id,
            subject=subject,
            start_time=datetime.now(timezone.utc),
            submitted=False,
            score=0,
            answers="{}"
        )
        db.session.add(new_session)
        db.session.commit()
        session["session_id"] = new_session.id
        return jsonify({"success": True})

    # If this is the first time they are starting, update the start_time to NOW
    if not exam_session.subject:
        exam_session.start_time = datetime.now(timezone.utc)
        
    exam_session.subject = subject
    db.session.commit()

    return jsonify({"success": True})

@app.route("/api/questions", methods=["GET"])
def get_questions():
    """
    Return exam questions (without the correct answers).
    Frontend uses this to render the question list.
    """
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    target_count = 40

    if exam_session and exam_session.subject:
        q_objs = Question.query.filter_by(subject=exam_session.subject).order_by(Question.id).all()
        
        if not q_objs:
            # Fallback if the selected subject has no questions
            q_objs = Question.query.order_by(Question.id).all()
            
        # Get IDs of questions already answered by this student in previous sessions
        student_id = session.get("student_id")
        answered_qids = db.session.query(StudentAnswer.question_id).join(ExamSession).filter(
            ExamSession.student_id == student_id,
            ExamSession.subject == exam_session.subject,
            ExamSession.id != sid
        ).all()
        answered_qids = [q[0] for q in answered_qids]
        
        # Filter out answered questions
        unanswered = [q for q in q_objs if q.id not in answered_qids]
        
        # If they exhausted all questions, reset and give them from the full pool
        if not unanswered:
            unanswered = q_objs

        q_objs = unanswered[:target_count]
    else:
        q_objs = Question.query.order_by(Question.id).all()[:target_count]
        
    safe_questions = []
    for q in q_objs:
        safe_questions.append({"id": q.id, "text": q.text, "options": parse_question_options(q), "subject": q.subject})

    # Save the assigned IDs into the session so we know exactly which 10 questions were given
    assigned_ids = [q.id for q in q_objs]
    current_answers = {}
    if exam_session.answers:
        try:
            current_answers = json.loads(exam_session.answers)
        except Exception:
            pass
    current_answers["_assigned_ids"] = assigned_ids
    exam_session.answers = json.dumps(current_answers)
    db.session.commit()

    start_time = exam_session.start_time
    if start_time and start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds() if start_time else 0
    remaining = max(0, len(safe_questions) * 60 - elapsed)

    return jsonify({
        "questions": safe_questions,
        "total": len(safe_questions),
        "duration_minutes": len(safe_questions),
        "remaining_secs": int(remaining)
    })


@app.route("/api/session-status", methods=["GET"])
def session_status():
    """
    Return the current session status including time remaining and violations.
    Frontend polls this every minute to stay in sync.
    """
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    violations = Violation.query.filter_by(session_id=sid).count()
    # trust_score logic removed
    current_answers = {}
    if exam_session.answers:
        try:
            current_answers = json.loads(exam_session.answers)
        except Exception:
            pass
    assigned_ids = current_answers.get("_assigned_ids", [])
    duration_minutes = len(assigned_ids) if assigned_ids else EXAM_DURATION_MINUTES

    start_time = exam_session.start_time
    if start_time and start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    elapsed    = (datetime.now(timezone.utc) - start_time).total_seconds()
    remaining  = max(0, duration_minutes * 60 - elapsed)

    return jsonify({
        "submitted":       exam_session.submitted,
        "violations":      violations,
        "remaining_secs":  int(remaining),
        "start_time":      exam_session.start_time.replace(tzinfo=timezone.utc).isoformat(),
        "student_name":   session.get("student_name", "Student"),
    })


@app.route("/api/student-details", methods=["GET"])
def student_details():
    """Return the current student's profile and exam history."""
    student_id = session.get("student_id")
    if not student_id:
        return jsonify({"error": "Not authenticated"}), 401

    student = db.session.get(Student, student_id)
    if not student:
        return jsonify({"error": "Student not found"}), 404

    sessions = ExamSession.query.filter_by(student_id=student_id).order_by(ExamSession.start_time.desc()).all()
    completed = [s for s in sessions if s.submitted]
    active_sessions = [s for s in sessions if not s.submitted]
    history = []
    for s in sessions:
        history.append({
            "id": s.id,
            "submitted": s.submitted,
            "auto_submitted": s.auto_submitted,
            "score": s.score,
            "start_time": s.start_time.replace(tzinfo=timezone.utc).isoformat() if s.start_time else None,
            "end_time": s.end_time.replace(tzinfo=timezone.utc).isoformat() if s.end_time else None,
            "violations": Violation.query.filter_by(session_id=s.id).count(),
        })

    avg_score = None
    if completed:
        avg_score = round(sum((s.score or 0) for s in completed) / len(completed), 1)

    return jsonify({
        "success": True,
        "name": student.name,
        "username": student.username,
        "classroom": student.classroom.name if student.classroom else None,
        "classroom_code": student.classroom.code if student.classroom else None,
        "total_sessions": len(sessions),
        "completed_exams": len(completed),
        "active_sessions": len(active_sessions),
        "average_score": avg_score,
        "history": history,
    })


@app.route("/api/result", methods=["GET"])
def get_result():
    """Return the submitted exam result for the current session."""
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    if not exam_session.submitted:
        return jsonify({"error": "Exam not submitted yet"}), 400

    violations = Violation.query.filter_by(session_id=sid).count()
    score = exam_session.score or 0

    saved_answers = {}
    if exam_session.answers:
        saved_answers = json.loads(exam_session.answers)

    q_objs = questions_for_session_answers(exam_session, saved_answers)

    total_q = len(q_objs)
    percentage = round(score / total_q * 100, 1) if total_q else 0

    breakdown = []
    for q in q_objs:
        student_ans = saved_answers.get(str(q.id))
        is_correct = False
        if student_ans is not None and int(student_ans) == int(q.correct):
            is_correct = True
            
        breakdown.append({
            "id": q.id,
            "text": q.text,
            "options": parse_question_options(q),
            "chosen_index": int(student_ans) if student_ans is not None else None,
            "correct_index": q.correct,
            "is_correct": is_correct
        })

    # Fetch detailed violations
    violation_records = Violation.query.filter_by(session_id=sid).order_by(Violation.timestamp).all()
    detailed_violations = []
    for v in violation_records:
        detailed_violations.append({
            "id": v.id,
            "type": v.type,
            "details": v.details,
            "timestamp": v.timestamp.replace(tzinfo=timezone.utc).isoformat() if v.timestamp else None,
            "image_data": v.image_data
        })

    return jsonify({
        "success":        True,
        "score":          score,
        "total":          total_q,
        "percentage":     percentage,
        "violations":     violations,
        "detailed_violations": detailed_violations,
        "auto_submitted": exam_session.auto_submitted,
        "student_name":   session.get("student_name", "Student"),
        "breakdown":      breakdown
    })


# â”€â”€â”€ API: Violations â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.route("/api/violation", methods=["POST"])
def log_violation():
    """
    Log a proctoring violation and check if auto-submit should trigger.
    Expects JSON: { type, details }
    Returns: { total_violations, auto_submit }
    """
    exam_session, error = get_active_exam_session()
    if error:
        return error
    sid = exam_session.id

    data    = request.get_json(silent=True) or {}
    v_type = normalize_violation_type(data.get("type"))
    details = str(data.get("details") or VIOLATION_LABELS.get(v_type, "Proctoring violation detected."))[:255]
    
    if v_type not in IMPORTANT_VIOLATIONS:
        return jsonify({"error": "Unknown or unsupported violation type"}), 400

    new_v = Violation(session_id=sid, type=v_type, details=details, confidence=1.0)
    db.session.add(new_v)
    db.session.commit()
    
    # trust_score logic removed
    auto_submit = False
    
    if v_type in ["multiple_faces", "identity_mismatch"]:
        auto_submit = True
        
    # Auto-submit if they repeatedly break browser rules (e.g., 3 strikes)
    if v_type in ["tab_switch", "fullscreen_exit", "right_click"]:
        strike_count = Violation.query.filter_by(session_id=sid, type=v_type).count()
        if strike_count >= 3:
            auto_submit = True

    if auto_submit:
        # Mark session as auto-submitted
        exam_session = db.session.get(ExamSession, sid)
        if exam_session and not exam_session.submitted:
            exam_session.submitted      = True
            exam_session.auto_submitted = True
            exam_session.end_time       = datetime.now(timezone.utc)
            db.session.commit()

    return jsonify({
        "success": True, 
        "violations": Violation.query.filter_by(session_id=sid).count(),
        "logged_type": v_type,
        "label": VIOLATION_LABELS.get(v_type, v_type.replace("_", " ").title()),
        "auto_submit": auto_submit,
        "auto_submit_reason": "Critical Identity Violation Detected." if auto_submit else ""
    })


# ——————————————————————————————————————————————————————————————

# Load MTCNN for highly accurate deep-learning based face and eye detection
mtcnn_detector = MTCNN() if MTCNN is not None else None
# Load YOLOv4-tiny for object detection (e.g. mobile phones)
net = None
layer_names = []
output_layers = []
if cv2 is not None and hasattr(cv2, "dnn") and np is not None and os.path.exists("yolov4-tiny.cfg") and os.path.exists("yolov4-tiny.weights"):
    net = cv2.dnn.readNet("yolov4-tiny.weights", "yolov4-tiny.cfg")
    layer_names = net.getLayerNames()
    # Handle older vs newer OpenCV getUnconnectedOutLayers() return format
    unconnected = net.getUnconnectedOutLayers()
    if len(unconnected) > 0 and isinstance(unconnected[0], (list, np.ndarray)):
        output_layers = [layer_names[i[0] - 1] for i in unconnected]
    else:
        output_layers = [layer_names[i - 1] for i in unconnected]
# COCO dataset class 67 is 'cell phone' (0-indexed). So class id 67.



@app.route("/api/proctor/verify-initial", methods=["POST"])
def verify_initial_face():
    """
    Authenticate the student's face before allowing them to start the exam.
    Expects JSON: { video_frame: "data:image/jpeg;base64,..." }
    """
    student_id = session.get("student_id")
    
    if not student_id:
        return jsonify({"error": "Not authenticated"}), 401

    data = request.get_json(silent=True) or {}
    video_frame_b64 = data.get("video_frame")
    
    if not video_frame_b64:
        return jsonify({"error": "No video frame provided"}), 400

    try:
        if "," in video_frame_b64:
            video_frame_b64 = video_frame_b64.split(",")[1]
            
        image_data = base64.b64decode(video_frame_b64)
        np_arr = np.frombuffer(image_data, np.uint8)
        img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
        
        if img is None:
            return jsonify({"error": "Invalid image data"}), 400

        # Detect face first to ensure there's exactly one
        img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        results = mtcnn_detector.detect_faces(img_rgb)
        valid_results = [r for r in results if r['confidence'] > 0.75]
        faces = [r['box'] for r in valid_results]
        
        # Only count highly confident / large faces as multiple faces to avoid poster/shadow false positives
        strict_faces = [r for r in results if r['confidence'] > 0.90 and r['box'][2] > 40]

        if len(faces) == 0:
            return jsonify({"verified": False, "error": "No face detected in the frame. Please look at the camera."})
        elif len(strict_faces) > 1:
            return jsonify({"verified": False, "error": "Multiple faces detected. Please ensure you are alone."})

        student = db.session.get(Student, student_id)
        if not student or not student.face_image:
            # If the student somehow registered without a photo, allow them to bypass or block?
            # We should probably block if the system requires it. Let's return error.
            return jsonify({"error": "No registered face photo found for this account."}), 400

        reg_b64 = student.face_image
        if "," in reg_b64:
            reg_b64 = reg_b64.split(",")[1]
            
        reg_data = base64.b64decode(reg_b64)
        reg_np = np.frombuffer(reg_data, np.uint8)
        reg_img = cv2.imdecode(reg_np, cv2.IMREAD_COLOR)

        try:
            result = DeepFace.verify(img1_path=img, img2_path=reg_img, enforce_detection=True, model_name="VGG-Face", detector_backend="mtcnn")
            # Use VGG-Face's highly tuned default threshold for optimal accuracy
            distance = result.get("distance", 1.0)
            is_verified = result.get("verified", False)
        except ValueError:
            return jsonify({"verified": False, "error": "Face detection failed. Ensure good lighting and look straight at the camera."})
            
        if is_verified:
            return jsonify({"verified": True})
        else:
            return jsonify({"verified": False, "error": f"Face mismatch (Distance: {distance:.2f}). Please match the registered profile."})

    except Exception as e:
        import traceback
        err_msg = traceback.format_exc()
        try:
            with open("debug.txt", "w") as f:
                f.write(err_msg)
            print(f"Error during initial face verification: {repr(e)}")
        except:
            pass
        return jsonify({"error": f"An error occurred: {repr(e)}"}), 500
@app.route("/api/proctor/analyze", methods=["POST"])
def analyze_proctor_data():
    """
    Analyze periodic webcam frames and audio chunks from the frontend.
    Expects JSON: { video_frame: "data:image/jpeg;base64,...", audio_chunk: "base64_encoded_wav_data" }
    Returns: { new_violations: [{type, details}] }
    """
    exam_session, error = get_active_exam_session()
    if error:
        return error
    sid = exam_session.id

    data = request.get_json(silent=True) or {}
    video_frame_b64 = data.get("video_frame")
    audio_chunk_b64 = data.get("audio_chunk")
    
    new_violations = []

    # 1. Process Video Frame (OpenCV)
    if video_frame_b64:
        try:
            # Strip the data URL prefix if present
            if "," in video_frame_b64:
                video_frame_b64 = video_frame_b64.split(",")[1]
                
            image_data = base64.b64decode(video_frame_b64)
            np_arr = np.frombuffer(image_data, np.uint8)
            img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            
            if img is not None:
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                
                # Check for camera occlusion (is the image too dark?)
                mean_brightness = np.mean(gray)
                if mean_brightness < 15:
                    new_violations.append({"type": "camera_covered", "details": "The webcam appears to be covered or it is completely dark."})
                    # Skip face/object detection if covered
                else:
                    person_detected = False

                    # Run YOLOv4-tiny object detection for mobile phones
                    if net is not None:
                        blob = cv2.dnn.blobFromImage(img, 1/255.0, (416, 416), swapRB=True, crop=False)
                        net.setInput(blob)
                        outs = net.forward(output_layers)
                        
                        book_detected = False
                        device_detected = False
                        
                        person_conf = 0.0
                        book_conf = 0.0
                        device_conf = 0.0
                        
                        for out in outs:
                            for detection in out:
                                scores = detection[5:]
                                class_id = np.argmax(scores)
                                confidence = float(scores[class_id])
                                # Classes: 62 (tvmonitor), 63 (laptop), 67 (cell phone)
                                if class_id in [62, 63, 67] and confidence > 0.15:
                                    device_detected = True
                                    device_conf = max(device_conf, confidence)
                                # Class 73 is book in COCO
                                elif class_id == 73 and confidence > 0.15:
                                    book_detected = True
                                    book_conf = max(book_conf, confidence)
                                # Class 0 is person in COCO (lowered to 0.15 for robustness)
                                elif class_id == 0 and confidence > 0.15:
                                    person_detected = True
                                    person_conf = max(person_conf, confidence)
                                    
                        if device_detected:
                            new_violations.append({"type": "device_detected", "details": "A restricted device (smartphone, laptop, PC, or monitor) was detected in the frame.", "confidence": round(device_conf, 3)})
                        if book_detected:
                            new_violations.append({"type": "restricted_object", "details": "A book or physical notes were detected in the frame.", "confidence": round(book_conf, 3)})
                        if not person_detected:
                            new_violations.append({"type": "no_person", "details": "No person detected. You may have left the frame or bent fully out of view.", "confidence": None})

                    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                    results = mtcnn_detector.detect_faces(img_rgb)
                    valid_results = [r for r in results if r['confidence'] > 0.75]
                    faces = [r['box'] for r in valid_results]
                    
                    # Only count highly confident / large faces as multiple faces to avoid poster/shadow false positives
                    strict_faces = [r for r in results if r['confidence'] > 0.90 and r['box'][2] > 40]
                    
                    no_person_already_detected = any(v["type"] == "no_person" for v in new_violations)
                    if len(faces) == 0 and not person_detected and not no_person_already_detected:
                        new_violations.append({"type": "no_person", "details": "No face/person detected in the frame.", "confidence": None})
                    elif len(faces) == 0 and person_detected:
                        pass 
                    elif len(strict_faces) > 1:
                        max_conf = float(max([f['confidence'] for f in strict_faces]))
                        new_violations.append({"type": "multiple_faces", "details": f"Multiple faces ({len(strict_faces)}) detected.", "confidence": round(max_conf, 3)})
                    
                    # Verify identity only if at least one face is detected
                    if len(faces) > 0:
                        (fx, fy, fw, fh) = faces[0]
                        face_roi_color = img[max(0, fy-20):fy+fh+20, max(0, fx-20):fx+fw+20] # slightly padded
                        
                        # Eye Tracking & Head Pose
                        keypoints = valid_results[0].get('keypoints', {})
                        if not keypoints or 'left_eye' not in keypoints or 'right_eye' not in keypoints or 'nose' not in keypoints:
                            new_violations.append({"type": "looking_away", "details": "Face partially obscured or looking away.", "confidence": None})
                        else:
                            le = keypoints['left_eye']
                            re = keypoints['right_eye']
                            nose = keypoints['nose']
                            dist_left = abs(nose[0] - le[0])
                            dist_right = abs(nose[0] - re[0])
                            if dist_left > 0 and dist_right > 0:
                                ratio = dist_left / dist_right
                                if ratio > 3.0 or ratio < 0.33:
                                    conf_val = round(min(max(ratio, 1/ratio)/10.0, 0.99), 3)
                                    new_violations.append({"type": "looking_away", "details": "Head turned sharply away from screen.", "confidence": conf_val})

                        student_id = session.get("student_id")
                        if student_id:
                            student = db.session.get(Student, student_id)
                            if student and student.face_image:
                                try:
                                    reg_b64 = student.face_image
                                    if "," in reg_b64:
                                        reg_b64 = reg_b64.split(",")[1]
                                    reg_data = base64.b64decode(reg_b64)
                                    reg_np = np.frombuffer(reg_data, np.uint8)
                                    reg_img = cv2.imdecode(reg_np, cv2.IMREAD_COLOR)
                                    
                                    if face_roi_color.size == 0:
                                        face_roi_color = img

                                    result = DeepFace.verify(img1_path=img, img2_path=reg_img, enforce_detection=True, model_name="VGG-Face", detector_backend="mtcnn")
                                    distance = float(result.get("distance", 1.0))
                                    is_verified = result.get("verified", False)
                                    if not is_verified:
                                        new_violations.append({"type": "identity_mismatch", "details": f"The person in the webcam does not match the registered face. (Dist: {distance:.2f})", "confidence": round(distance, 3)})
                                except ValueError:
                                    pass
                                except Exception as df_err:
                                    print(f"DeepFace verification error: {df_err}")
                                
        except Exception as e:
            print(f"Error processing video frame: {e}")

    # 2. Process Audio Chunk
    if audio_chunk_b64:
        try:
            audio_data = base64.b64decode(audio_chunk_b64)
            y = np.frombuffer(audio_data, dtype=np.float32)

            if len(y) > 0:
                rms = librosa.feature.rms(y=y)
                max_energy = np.max(rms)

                if max_energy > 0.10:
                    new_violations.append({"type": "audio_noise", "details": "Significant background noise or talking detected.", "confidence": float(round(max_energy, 3))})
        except Exception as e:
            print(f"Error processing audio chunk: {e}")

    auto_submit = False
    detected_types = [v["type"] for v in new_violations]
    
    confirmed_violations = []
    
    for v_data in new_violations:
        v_type = normalize_violation_type(v_data["type"])
        v_conf = v_data.get("confidence")
        details = str(v_data.get("details") or VIOLATION_LABELS.get(v_type, "Proctoring violation detected."))[:255]
        
        # Buffer everything
        if v_type in ["multiple_faces", "identity_mismatch", "device_detected", "restricted_object"]:
            count_key = f"crit_viol_count_{v_type}_{sid}"
            current_count = session.get(count_key, 0) + 1
            session[count_key] = current_count
            if current_count >= 1:
                v = Violation(session_id=sid, type=v_type, details=details, image_data=video_frame_b64, confidence=v_conf)
                db.session.add(v)
                confirmed_violations.append({**v_data, "type": v_type, "label": VIOLATION_LABELS.get(v_type, v_type.replace("_", " ").title())})
                session[count_key] = 0
                if v_type in ["multiple_faces", "identity_mismatch"]:
                    auto_submit = True
                
        elif v_type in ["audio_noise", "looking_away", "camera_covered", "no_person"]:
            count_key = f"low_viol_count_{v_type}_{sid}"
            current_count = session.get(count_key, 0) + 1
            session[count_key] = current_count
            # Audio noise triggers after ~90s (30 frames). Look away triggers after 30 frames.
            if current_count >= 3:
                v = Violation(session_id=sid, type=v_type, details=details, image_data=video_frame_b64 if v_type in ["camera_covered", "no_person"] else None, confidence=v_conf)
                db.session.add(v)
                confirmed_violations.append({**v_data, "type": v_type, "label": VIOLATION_LABELS.get(v_type, v_type.replace("_", " ").title())})
                
                # Check for repeated violations to trigger auto-submit (5 strikes)
                strike_count = Violation.query.filter_by(session_id=sid, type=v_type).count()
                if strike_count >= 5:
                    auto_submit = True
                session[count_key] = 0 
                
        else:
            v = Violation(session_id=sid, type=v_type, details=details, image_data=video_frame_b64, confidence=v_conf)
            db.session.add(v)
            confirmed_violations.append({**v_data, "type": v_type, "label": VIOLATION_LABELS.get(v_type, v_type.replace("_", " ").title())})
                
    # Reset count if no violation detected this frame
    if "audio_noise" not in detected_types:
        session[f"low_viol_count_audio_noise_{sid}"] = 0
    if "looking_away" not in detected_types:
        session[f"low_viol_count_looking_away_{sid}"] = 0
    if "multiple_faces" not in detected_types:
        session[f"crit_viol_count_multiple_faces_{sid}"] = 0
    if "identity_mismatch" not in detected_types:
        session[f"crit_viol_count_identity_mismatch_{sid}"] = 0
    if "device_detected" not in detected_types:
        session[f"crit_viol_count_device_detected_{sid}"] = 0
    if "restricted_object" not in detected_types:
        session[f"crit_viol_count_restricted_object_{sid}"] = 0
    if "camera_covered" not in detected_types:
        session[f"low_viol_count_camera_covered_{sid}"] = 0
    if "no_person" not in detected_types:
        session[f"low_viol_count_no_person_{sid}"] = 0
    
    
    db.session.commit()
    
    if auto_submit:
        exam_session.auto_submitted = True
        exam_session.submitted      = True
        if not exam_session.end_time:
            exam_session.end_time       = datetime.now(timezone.utc)
        db.session.commit()
    
    # trust_score logic removed

    # We send back all violations so the UI can show local warnings for low severity 
    # without them being recorded permanently until 90s have passed.
    # But wait, earlier we filtered them out to stop the beeping. 
    # Let's filter them out unless they hit the 30 count? 
    # The user wants local UI warning, but maybe no sound?
    # Let's send them back. The UI will just show them.
    
    return jsonify({
        "success": True, 
        "new_violations": confirmed_violations,
        "violations": Violation.query.filter_by(session_id=sid).count(),
        "auto_submit": auto_submit,
        "auto_submit_reason": "Critical Identity Violation Detected." if auto_submit else ""
    })

@app.route("/api/save-answer", methods=["POST"])
def save_answer():
    """
    Save a single answer as the student progresses.
    Expects JSON: { question_id, answer_index }
    """
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    data     = request.get_json(silent=True) or {}
    q_id     = str(data.get("question_id"))
    ans_idx  = data.get("answer_index")

    if exam_session.submitted:
        return jsonify({"error": "Session invalid or already submitted"}), 400

    # Persist as a StudentAnswer row (upsert)
    try:
        q_int = int(q_id)
    except Exception:
        return jsonify({"error": "Invalid question id"}), 400

    existing = StudentAnswer.query.filter_by(session_id=sid, question_id=q_int).first()
    if existing:
        existing.selected = int(ans_idx)
        existing.timestamp = datetime.now(timezone.utc)
    else:
        new_ans = StudentAnswer(session_id=sid, question_id=q_int, selected=int(ans_idx))
        db.session.add(new_ans)

    # Also keep the JSON blob for compatibility
    answers = json.loads(exam_session.answers or "{}")
    answers[q_id] = ans_idx
    exam_session.answers = json.dumps(answers)
    db.session.commit()

    return jsonify({"success": True, "saved": len(answers)})



# ——————————————————————————————————————————————————————————————

@app.route("/api/submit", methods=["POST"])
def submit_exam():
    """
    Grade and finalize the exam.
    Expects JSON: { answers }  — dict of {question_id: answer_index}
    Returns: { score, total, percentage, violations, auto_submitted }
    """
    sid = session.get("session_id")
    if not sid:
        return jsonify({"error": "Not authenticated"}), 401
    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return jsonify({"error": "Session not found"}), 404

    data         = request.get_json(silent=True) or {}
    answers_raw  = data.get("answers", {})
    # Merge any last-second answers with the ones already saved (JSON + DB answers)
    saved_answers = json.loads(exam_session.answers or "{}")
    if not isinstance(answers_raw, dict):
        answers_raw = {}
    saved_answers.update({str(k): v for k, v in answers_raw.items()})

    # Include answers persisted in StudentAnswer rows (DB wins)
    db_answers = StudentAnswer.query.filter_by(session_id=sid).all()
    for a in db_answers:
        saved_answers[str(a.question_id)] = a.selected

    # Grade the exam using questions from DB
    score = 0
    q_objs = questions_for_session_answers(exam_session, saved_answers)
        
    for q in q_objs:
        submitted_ans = saved_answers.get(str(q.id))
        if submitted_ans is not None and int(submitted_ans) == int(q.correct):
            score += 1

    violations = Violation.query.filter_by(session_id=sid).count()

    # Finalize session
    exam_session.submitted = True
    exam_session.end_time  = datetime.now(timezone.utc)
    exam_session.score     = score
    exam_session.answers   = json.dumps(saved_answers)
    db.session.commit()

    total_q = len(q_objs)
    percentage = round(score / total_q * 100, 1) if total_q else 0

    return jsonify({
        "success":        True,
        "score":          score,
        "total":          total_q,
        "percentage":     percentage,
        "violations":     violations,
        "auto_submitted": exam_session.auto_submitted,
        "student_name":   session.get("student_name", "Student"),
    })


# ——————————————————————————————————————————————————————————————

@app.route("/api/admin/stats", methods=["GET"])
def admin_stats():
    """Return overall exam statistics for the admin dashboard."""
    admin_id = session.get("admin_id")
    if admin_id is None:
        return jsonify({"error": "Not authorized"}), 401

    is_director = session.get("is_director", False)
    
    if is_director:
        student_query = Student.query
        session_query = ExamSession.query
        violation_query = Violation.query
        classroom_count = Classroom.query.count()
    else:
        classroom_ids = [c.id for c in Classroom.query.filter_by(created_by=admin_id).all()]
        student_query = Student.query.filter(Student.classroom_id.in_(classroom_ids))
        student_ids = [s.id for s in student_query.all()]
        session_query = ExamSession.query.filter(ExamSession.student_id.in_(student_ids))
        session_ids = [s.id for s in session_query.all()]
        violation_query = Violation.query.filter(Violation.session_id.in_(session_ids))
        classroom_count = len(classroom_ids)

    total_students = student_query.count()
    total_sessions = session_query.count()
    completed = session_query.filter_by(submitted=True).count()
    avg_score = 0
    total_violations = violation_query.count()

    if completed > 0:
        completed_sessions = session_query.filter_by(submitted=True).all()
        scores = [s.score for s in completed_sessions if s.score is not None]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0

    return jsonify({
        "total_students": total_students,
        "total_sessions": total_sessions,
        "completed_exams": completed,
        "average_score": avg_score,
        "total_violations": total_violations,
        "classroom_count": classroom_count,
        "subjects": ["Web Dev", "Python", "DSA", "Java"],
        "question_count": Question.query.count(),
        "is_director": is_director,
    })


@app.route("/api/admin/all-results", methods=["GET"])
def admin_all_results():
    """Return all exam results for all students."""
    admin_id = session.get("admin_id")
    if admin_id is None:
        return jsonify({"error": "Not authorized"}), 401

    is_director = session.get("is_director", False)
    if is_director:
        sessions = ExamSession.query.filter_by(submitted=True).all()
    else:
        classroom_ids = [c.id for c in Classroom.query.filter_by(created_by=admin_id).all()]
        student_ids = [s.id for s in Student.query.filter(Student.classroom_id.in_(classroom_ids)).all()]
        sessions = ExamSession.query.filter(ExamSession.student_id.in_(student_ids), ExamSession.submitted==True).all()
    results = []

    for exam_session in sessions:
        student = db.session.get(Student, exam_session.student_id)
        violations = Violation.query.filter_by(session_id=exam_session.id).count()
        results.append({
            "session_id": exam_session.id,
            "student_name": student.name if student else "Unknown",
            "student_username": student.username if student else "Unknown",
            "score": exam_session.score,
            "percentage": round((exam_session.score / Question.query.count() * 100), 1) if exam_session.score else 0,
            "total_questions": Question.query.count(),
            "violations": violations,
            "auto_submitted": exam_session.auto_submitted,
            "start_time": exam_session.start_time.replace(tzinfo=timezone.utc).isoformat() if exam_session.start_time else None,
            "end_time": exam_session.end_time.replace(tzinfo=timezone.utc).isoformat() if exam_session.end_time else None,
        })

    return jsonify({"success": True, "results": results, "total": len(results)})


@app.route("/api/admin/questions", methods=["GET"])
def admin_get_questions():
    """Return all questions with correct answers (admin view)."""
    if session.get("admin_id") is None:
        return jsonify({"error": "Not authorized"}), 401
    q_objs = Question.query.order_by(Question.id).all()[:40]
    questions = []
    for q in q_objs:
        questions.append({"id": q.id, "subject": q.subject, "text": q.text, "options": parse_question_options(q), "correct": q.correct})

    return jsonify({"success": True, "questions": questions, "total": len(questions)})


@app.route("/api/admin/students", methods=["GET"])
def admin_get_students():
    """Return all students and their exam progress."""
    admin_id = session.get("admin_id")
    if admin_id is None:
        return jsonify({"error": "Not authorized"}), 401

    is_director = session.get("is_director", False)
    if is_director:
        students = Student.query.all()
    else:
        classroom_ids = [c.id for c in Classroom.query.filter_by(created_by=admin_id).all()]
        students = Student.query.filter(Student.classroom_id.in_(classroom_ids)).all()
    student_data = []

    for student in students:
        sessions = ExamSession.query.filter_by(student_id=student.id).all()
        completed = [s for s in sessions if s.submitted]
        avg_score = None
        if completed:
            scores = [s.score for s in completed if s.score]
            avg_score = round(sum(scores) / len(scores), 1) if scores else None

        student_data.append({
            "id": student.id,
            "name": student.name,
            "username": student.username,
            "classroom": student.classroom.name if student.classroom else None,
            "classroom_code": student.classroom.code if student.classroom else None,
            "total_sessions": len(sessions),
            "completed": len(completed),
            "average_score": avg_score,
            "face_image": student.face_image
        })

    return jsonify({"success": True, "students": student_data, "total": len(student_data)})


@app.route("/api/admin/create-student", methods=["POST"])
def admin_create_student():
    """Admin creates a new student with a photo."""
    if session.get("admin_id") is None:
        return jsonify({"error": "Not authorized"}), 401

    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    username = str(data.get("username", "")).strip().lower()
    password = str(data.get("password", "")).strip()
    classroom_code = str(data.get("classroom_code", "")).strip()
    face_image = data.get("face_image", "")

    if not name or not username or not password:
        return jsonify({"error": "Name, username, and password are required."}), 400

    if Student.query.filter(func.lower(Student.username) == username).first() or Admin.query.filter(func.lower(Admin.username) == username).first():
        return jsonify({"error": "That username is already taken."}), 400

    classroom = None
    if classroom_code:
        classroom = Classroom.query.filter_by(code=classroom_code).first()
        if not classroom:
            return jsonify({"error": f"Classroom code '{classroom_code}' not found."}), 404

    new_student = Student(
        username=username,
        password=generate_password_hash(password),
        name=name,
        classroom=classroom,
        face_image=face_image
    )
    db.session.add(new_student)
    db.session.commit()

    return jsonify({"success": True, "message": "Student created successfully."})


# â”€â”€â”€ Database Initialization â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def init_db():
    """Create tables and seed application data."""
    return initialize_database(app)

# â”€â”€â”€ Entry Point â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    return jsonify({"success": True, "questions": questions, "total": len(questions)})
    db.session.commit()

    return jsonify({"success": True, "message": "Student created successfully."})

def init_db():
    return initialize_database(app)

if __name__ == '__main__':
    init_db()
    app.run(debug=False, host='127.0.0.1', port=5000)

@app.route('/log-error', methods=['POST'])
def log_error():
    print('FRONTEND ERROR:', request.json)
    return jsonify({'status': 'ok'})

@app.after_request
def add_header(r):
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    r.headers["Pragma"] = "no-cache"
    r.headers["Expires"] = "0"
    return r
