"""Database models for the exam proctoring application."""

from datetime import datetime, timezone

from .extensions import db


class Student(db.Model):
    """Stores student login credentials and classroom membership."""

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    classroom_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=True)
    face_image = db.Column(db.Text, nullable=True)
    classroom = db.relationship("Classroom", backref="students", lazy=True)


class Admin(db.Model):
    """Stores admin login credentials and classroom ownership."""

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    is_director = db.Column(db.Boolean, default=False)
    classrooms = db.relationship("Classroom", backref="creator", lazy=True)


class Classroom(db.Model):
    """Represents a learning classroom or group."""

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    code = db.Column(db.String(40), unique=True, nullable=False)
    description = db.Column(db.String(255), default="")
    created_by = db.Column(db.Integer, db.ForeignKey("admin.id"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ExamSession(db.Model):
    """Tracks each student's exam attempt."""

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)
    start_time = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    end_time = db.Column(db.DateTime(timezone=True), nullable=True)
    submitted = db.Column(db.Boolean, default=False)
    auto_submitted = db.Column(db.Boolean, default=False)
    score = db.Column(db.Integer, nullable=True)
    answers = db.Column(db.Text, default="{}")
    subject = db.Column(db.String(60), nullable=True)


class Violation(db.Model):
    """Logs every proctoring violation for a session."""

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("exam_session.id"), nullable=False)
    type = db.Column(db.String(50), nullable=False)
    timestamp = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    details = db.Column(db.String(255), default="")
    image_data = db.Column(db.Text, nullable=True)
    confidence = db.Column(db.Float, nullable=True)


class Question(db.Model):
    """Stores a single multiple-choice question."""

    id = db.Column(db.Integer, primary_key=True)
    subject = db.Column(db.String(60), nullable=True)
    text = db.Column(db.Text, nullable=False)
    options = db.Column(db.Text, nullable=False)
    correct = db.Column(db.Integer, nullable=False)


class StudentAnswer(db.Model):
    """Stores one student's answer for a question in a session."""

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("exam_session.id"), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("question.id"), nullable=False)
    selected = db.Column(db.Integer, nullable=False)
    timestamp = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

