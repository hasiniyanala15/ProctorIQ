import unittest

from app import app, db, init_db
from exam_proctor.database import sync_questions_to_db
from exam_proctor.models import Admin, Classroom, ExamSession, Question, Student
from exam_proctor.questions import QUESTIONS
from werkzeug.security import generate_password_hash


class ExamProctorTestCase(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        self.client = app.test_client()

        with app.app_context():
            db.create_all()
            init_db()

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def test_question_bank_syncs_existing_database(self):
        with app.app_context():
            db.session.query(Question).delete()
            db.session.commit()

            legacy_question = Question(
                id=1,
                subject="Web Dev",
                text="Legacy placeholder",
                options="[]",
                correct=0,
            )
            db.session.add(legacy_question)
            db.session.commit()

            sync_questions_to_db()

            synced_question = Question.query.get(1)
            self.assertEqual(synced_question.text, QUESTIONS[0]["text"])
            self.assertEqual(Question.query.count(), len(QUESTIONS))
            self.assertGreater(Question.query.filter_by(subject="Python").count(), 0)

    def test_index_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Begin Exam", response.data)

    def test_invalid_login(self):
        response = self.client.post(
            "/api/login",
            json={"username": "alice", "password": "wrong"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.get_json())

    def test_exam_page_has_fullscreen_restore_control(self):
        response = self.client.get("/exam")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Re-enter Fullscreen", response.data)

    def test_logout(self):
        login = self.client.post(
            "/api/login",
            json={"username": "alice", "password": "pass123"},
        )
        self.assertEqual(login.status_code, 200)

        logout = self.client.post("/api/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertTrue(logout.get_json().get("success"))

        status = self.client.get("/api/session-status")
        self.assertEqual(status.status_code, 401)

    def test_full_exam_flow(self):
        login = self.client.post(
            "/api/login",
            json={"username": "alice", "password": "pass123"},
        )
        self.assertEqual(login.status_code, 200)

        questions = self.client.get("/api/questions")
        self.assertEqual(questions.status_code, 200)
        data = questions.get_json()
        self.assertEqual(len(data["questions"]), 40)

        status = self.client.get("/api/session-status")
        self.assertEqual(status.status_code, 200)
        self.assertIn("remaining_secs", status.get_json())

        save = self.client.post(
            "/api/save-answer",
            json={"question_id": 1, "answer_index": 0},
        )
        self.assertEqual(save.status_code, 200)
        self.assertTrue(save.get_json().get("success"))

        submit = self.client.post(
            "/api/submit",
            json={"answers": {"1": 0}},
        )
        self.assertEqual(submit.status_code, 200)
        submit_data = submit.get_json()
        self.assertEqual(submit_data.get("score"), 1)
        self.assertEqual(submit_data.get("total"), 40)

        result = self.client.get("/api/result")
        self.assertEqual(result.status_code, 200)
        result_data = result.get_json()
        self.assertEqual(result_data.get("score"), 1)
        self.assertEqual(result_data.get("student_name"), "Alice Johnson")

    def test_dashboard_and_student_details_routes(self):
        login = self.client.post(
            "/api/login",
            json={"username": "alice", "password": "pass123"},
        )
        self.assertEqual(login.status_code, 200)

        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Proctoring Dashboard", dashboard.data)

        details = self.client.get("/student-details")
        self.assertEqual(details.status_code, 200)
        self.assertIn(b"Student Profile", details.data)

        profile = self.client.get("/api/student-details")
        self.assertEqual(profile.status_code, 200)
        profile_data = profile.get_json()
        self.assertEqual(profile_data.get("name"), "Alice Johnson")
        self.assertEqual(profile_data.get("username"), "alice")
        self.assertEqual(profile_data.get("active_sessions"), 1)

    def test_admin_login_and_dashboard(self):
        # Test admin login
        admin_login = self.client.post(
            "/api/admin-login",
            json={"username": "admin", "password": "admin123"},
        )
        self.assertEqual(admin_login.status_code, 200)
        self.assertTrue(admin_login.get_json().get("success"))

        # Test admin dashboard page loads
        dashboard = self.client.get("/admin-dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Admin Dashboard", dashboard.data)

        # Test admin stats API
        stats = self.client.get("/api/admin/stats")
        self.assertEqual(stats.status_code, 200)
        stats_data = stats.get_json()
        self.assertIn("total_students", stats_data)
        self.assertIn("total_sessions", stats_data)
        self.assertIn("completed_exams", stats_data)

        # Test admin questions view
        questions = self.client.get("/api/admin/questions")
        self.assertEqual(questions.status_code, 200)
        questions_data = questions.get_json()
        self.assertEqual(len(questions_data.get("questions", [])), 40)
        # Check that correct answers are visible to admin
        self.assertIn("correct", questions_data["questions"][0])

        # Test admin students view
        students = self.client.get("/api/admin/students")
        self.assertEqual(students.status_code, 200)
        students_data = students.get_json()
        self.assertGreater(len(students_data.get("students", [])), 0)

    def test_admin_database_interface(self):
        with self.client.session_transaction() as session:
            session["admin_id"] = 1

        database_page = self.client.get("/admin/database")
        self.assertEqual(database_page.status_code, 200)
        self.assertIn(b"Database Interface", database_page.data)
        self.assertIn(b"All Questions", database_page.data)
        self.assertIn(b"Student Details", database_page.data)

    def test_non_director_stats_are_scoped_to_owned_classrooms(self):
        with app.app_context():
            teacher = Admin(
                username="teacher",
                password=generate_password_hash("teacher123"),
                name="Teacher One",
                is_director=False,
            )
            db.session.add(teacher)
            db.session.flush()

            classroom = Classroom(name="Room A", code="ROOMA", description="", created_by=teacher.id)
            db.session.add(classroom)
            db.session.flush()

            student_in_scope = Student(
                username="student-a",
                password=generate_password_hash("pass123"),
                name="Student A",
                classroom_id=classroom.id,
            )
            student_out_of_scope = Student(
                username="student-b",
                password=generate_password_hash("pass123"),
                name="Student B",
                classroom_id=None,
            )
            db.session.add_all([student_in_scope, student_out_of_scope])
            db.session.flush()

            db.session.add_all([
                ExamSession(student_id=student_in_scope.id, submitted=True, score=4),
                ExamSession(student_id=student_out_of_scope.id, submitted=True, score=2),
            ])
            db.session.commit()

        login = self.client.post(
            "/api/admin-login",
            json={"username": "teacher", "password": "teacher123"},
        )
        self.assertEqual(login.status_code, 200)

        stats = self.client.get("/api/admin/stats")
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.get_json().get("average_score"), 4.0)

    def test_admin_logout(self):
        # Admin login
        self.client.post(
            "/api/admin-login",
            json={"username": "admin", "password": "admin123"},
        )

        # Admin logout
        logout = self.client.post("/api/admin-logout")
        self.assertEqual(logout.status_code, 200)

        # Verify admin is logged out
        stats = self.client.get("/api/admin/stats")
        self.assertEqual(stats.status_code, 401)


if __name__ == "__main__":
    unittest.main()
