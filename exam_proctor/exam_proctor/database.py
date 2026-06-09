"""Database setup, compatibility migrations, and seed data."""

import json

from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash

from .extensions import db
from .models import Admin, Classroom, Question, Student
from .questions import QUESTIONS


def sync_questions_to_db():
    """Ensure the database question bank reflects the built-in question set."""
    for q in QUESTIONS:
        q_id = q.get("id")
        if q_id is None:
            continue

        q_rec = Question.query.get(q_id)
        if q_rec:
            q_rec.subject = q.get("subject")
            q_rec.text = q.get("text")
            q_rec.options = json.dumps(q.get("options", []))
            q_rec.correct = int(q.get("correct", 0))
        else:
            q_rec = Question(
                id=q_id,
                subject=q.get("subject"),
                text=q.get("text"),
                options=json.dumps(q.get("options", [])),
                correct=int(q.get("correct", 0)),
            )
            db.session.add(q_rec)

    db.session.commit()
    return Question.query.count()


def init_db(app):
    """Create tables and seed real student and admin data with classroom support."""
    with app.app_context():
        # ensure new columns and tables exist
        db.create_all()
        inspector = inspect(db.engine)
        if "student" in inspector.get_table_names():
            student_columns = [col["name"] for col in inspector.get_columns("student")]
            if "classroom_id" not in student_columns:
                with db.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE student ADD COLUMN classroom_id INTEGER"))
            if "face_image" not in student_columns:
                with db.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE student ADD COLUMN face_image TEXT"))

        if "violation" in inspector.get_table_names():
            violation_columns = [col["name"] for col in inspector.get_columns("violation")]
            if "details" not in violation_columns:
                if "whwdetails" in violation_columns:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE violation RENAME COLUMN whwdetails TO details"))
                else:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE violation ADD COLUMN details VARCHAR(255) DEFAULT ''"))
            if "image_data" not in violation_columns:
                with db.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE violation ADD COLUMN image_data TEXT"))

        db.create_all()

        # Seed classrooms first so students can be assigned to them
        if not Classroom.query.first():
            classroom_data = [
                Classroom(name="Computer Science 101", code="CS101", description="Foundational CS classroom."),
                Classroom(name="Python Programming", code="PY101", description="Core Python development."),
                Classroom(name="Data Structures", code="DSA101", description="Algorithms and problem solving."),
            ]
            db.session.add_all(classroom_data)
            db.session.commit()
            print("Seeded default classrooms: CS101, PY101, DSA101")

        if not Admin.query.filter(Admin.username.in_(["admin", "director", "coordinator"])).first():
            real_admins = [
                Admin(username="admin", password=generate_password_hash("admin123"), name="System Admin", is_director=True),
                Admin(username="director", password=generate_password_hash("Director@2026"), name="Exam Director"),
                Admin(username="coordinator", password=generate_password_hash("Coordinator@2026"), name="Exam Coordinator"),
            ]
            db.session.add_all(real_admins)
            db.session.commit()
            print("Seeded admin accounts: admin, director, coordinator")

        default_classroom = Classroom.query.first()
        demo_students = [
            ("alice", "Alice Johnson", "pass123"),
            ("bob", "Bob Smith", "pass123"),
            ("charlie", "Charlie Brown", "pass123"),
        ]
        for username, name, password in demo_students:
            if not Student.query.filter_by(username=username).first():
                db.session.add(Student(
                    username=username,
                    password=generate_password_hash(password),
                    name=name,
                    classroom_id=default_classroom.id if default_classroom else None,
                ))
        db.session.commit()

        # Sync the built-in question bank into the database so newer questions are visible
        synced_count = sync_questions_to_db()
        print(f"Synced {synced_count} questions into the database")


