"""Proctoring constants and shared helpers."""

from flask import jsonify, session

from .extensions import db
from .models import ExamSession, Violation


IMPORTANT_VIOLATIONS = [
    "multiple_faces",
    "identity_mismatch",
    "device_detected",
    "restricted_object",
    "camera_covered",
    "no_person",
    "looking_away",
    "audio_noise",
    "webcam_denied",
    "microphone_denied",
    "tab_switch",
    "fullscreen_exit",
    "copy_attempt",
    "cut_attempt",
    "right_click",
    "keyboard_shortcut",
    "window_resize",
]

VIOLATION_LABELS = {
    "multiple_faces": "Multiple Faces",
    "identity_mismatch": "Identity Mismatch",
    "device_detected": "Mobile/Device Detected",
    "restricted_object": "Book/Notes Detected",
    "camera_covered": "Camera Covered",
    "no_person": "No Person",
    "looking_away": "Looking Away",
    "audio_noise": "Microphone Noise",
    "webcam_denied": "Webcam Access Denied",
    "microphone_denied": "Microphone Access Denied",
    "tab_switch": "Tab Switch",
    "fullscreen_exit": "Fullscreen Exit",
    "copy_attempt": "Copy Attempt",
    "cut_attempt": "Cut Attempt",
    "right_click": "Right Click",
    "keyboard_shortcut": "Blocked Shortcut",
    "window_resize": "Window Resize",
}

CRITICAL_VIOLATIONS = {
    "multiple_faces",
    "identity_mismatch",
    "device_detected",
    "restricted_object",
    "webcam_denied",
    "microphone_denied",
}


def get_active_exam_session():
    """Return the authenticated student's active exam session, or an error tuple."""

    sid = session.get("session_id")
    student_id = session.get("student_id")
    if not sid or not student_id:
        return None, (jsonify({"error": "Not authenticated"}), 401)

    exam_session = db.session.get(ExamSession, sid)
    if not exam_session:
        return None, (jsonify({"error": "Session not found"}), 404)
    if exam_session.student_id != student_id:
        return None, (jsonify({"error": "Session does not belong to authenticated student"}), 403)
    if exam_session.submitted:
        return None, (jsonify({"error": "Session already submitted"}), 409)

    return exam_session, None


def normalize_violation_type(raw_type):
    v_type = str(raw_type or "").strip().lower()
    aliases = {
        "mobile": "device_detected",
        "mobile_detected": "device_detected",
        "phone_detected": "device_detected",
        "book": "restricted_object",
        "book_detected": "restricted_object",
        "mic_denied": "microphone_denied",
        "microphone_access_denied": "microphone_denied",
        "full_screen_exit": "fullscreen_exit",
    }
    return aliases.get(v_type, v_type)


def calculate_trust_score(sid):
    violations = Violation.query.filter_by(session_id=sid).all()
    score = 100
    for violation in violations:
        if violation.type in ["identity_mismatch", "multiple_faces", "device_detected"]:
            score -= 40
        elif violation.type in ["copy_attempt", "tab_switch", "right_click", "window_resize"]:
            score -= 15
        elif violation.type in ["camera_covered", "restricted_object", "no_person"]:
            score -= 10
        elif violation.type in ["audio_noise", "looking_away"]:
            score -= 2
    return max(0, score)

