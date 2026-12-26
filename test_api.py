import importlib
import os
import sys
import tempfile
import io
import types
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image
from werkzeug.datastructures import FileStorage

# Stub DeepFace so API smoke tests do not download ML models.
deepface_module = types.ModuleType("deepface")
deepface_module.DeepFace = MagicMock()
sys.modules["deepface"] = deepface_module

import app as attendance_app


class ApiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        attendance_app.DB_PATH = os.path.join(self.tmp.name, "test.db")
        attendance_app.FACE_DIR = os.path.join(self.tmp.name, "faces")
        attendance_app.ATTENDANCE_PHOTO_DIR = os.path.join(self.tmp.name, "attendance_photos")
        attendance_app.LOGO_DIR = os.path.join(self.tmp.name, "logos")
        os.makedirs(attendance_app.FACE_DIR, exist_ok=True)
        os.makedirs(attendance_app.ATTENDANCE_PHOTO_DIR, exist_ok=True)
        os.makedirs(attendance_app.LOGO_DIR, exist_ok=True)
        attendance_app.init_db()
        attendance_app.app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = attendance_app.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_face_capture_is_normalized_to_bounded_jpeg(self):
        os.makedirs(attendance_app.FACE_DIR, exist_ok=True)
        source = io.BytesIO()
        Image.new("RGB", (1600, 1200), (80, 120, 160)).save(source, format="PNG")
        source.seek(0)
        upload = FileStorage(stream=source, filename="large-face.png", content_type="image/png")
        path = attendance_app.save_image(upload)
        try:
            with Image.open(path) as saved:
                self.assertEqual(saved.format, "JPEG")
                self.assertLessEqual(max(saved.size), 640)
                self.assertEqual(saved.mode, "RGB")
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_server_liveness_requires_exactly_one_real_face(self):
        attendance_app.DeepFace.extract_faces.return_value = [
            {"is_real": True, "antispoof_score": 0.98}
        ]
        passed, score = attendance_app.verify_face_liveness("frame.jpg")
        self.assertTrue(passed)
        self.assertEqual(score, 0.98)
        attendance_app.DeepFace.extract_faces.assert_called_with(
            img_path="frame.jpg",
            detector_backend="opencv",
            enforce_detection=True,
            align=True,
            anti_spoofing=True,
        )

        attendance_app.DeepFace.extract_faces.return_value = [
            {"is_real": False, "antispoof_score": 0.12}
        ]
        passed, _ = attendance_app.verify_face_liveness("frame.jpg")
        self.assertFalse(passed)

        attendance_app.DeepFace.extract_faces.return_value = [
            {"is_real": True}, {"is_real": True}
        ]
        passed, _ = attendance_app.verify_face_liveness("frame.jpg")
        self.assertFalse(passed)

        attendance_app.DeepFace.extract_faces.return_value = [
            {"antispoof_score": 0.99}
        ]
        passed, _ = attendance_app.verify_face_liveness("frame.jpg")
        self.assertFalse(passed)

    def test_member_enrollment_requires_server_liveness(self):
        signup = self.client.post("/api/org/signup", json={
            "org_name": "Enrollment Org",
            "email": "enroll@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(signup.status_code, 200)
        attendance_app.DeepFace.extract_faces.return_value = [
            {"is_real": True, "antispoof_score": 0.97}
        ]
        attendance_app.DeepFace.represent.return_value = [{"embedding": [1.0, 0.0]}]
        image = io.BytesIO()
        Image.new("RGB", (160, 120), (100, 120, 140)).save(image, format="JPEG")
        image.seek(0)
        response = self.client.post("/api/admin/members", data={
            "full_name": "Live Member",
            "member_code": "LIVE-1",
            "face": (image, "face.jpg")
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["liveness_passed"])
        with attendance_app.connect() as conn:
            enrolled_path = conn.execute("SELECT face_path FROM people WHERE member_code='LIVE-1'").fetchone()["face_path"]
        self.assertTrue(os.path.exists(enrolled_path), "Enrolled face image must remain available for later matching")

        attendance_app.DeepFace.extract_faces.return_value = [
            {"is_real": False, "antispoof_score": 0.05}
        ]
        image = io.BytesIO()
        Image.new("RGB", (160, 120), (100, 120, 140)).save(image, format="JPEG")
        image.seek(0)
        rejected = self.client.post("/api/admin/members", data={
            "full_name": "Spoof Attempt",
            "member_code": "SPOOF-1",
            "face": (image, "face.jpg")
        }, content_type="multipart/form-data")
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.get_json()["status"], "liveness_failed")
        with attendance_app.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        self.assertEqual(count, 1)

    def test_member_enrollment_fails_closed_when_liveness_unavailable(self):
        self.client.post("/api/org/signup", json={
            "org_name": "Unavailable Org",
            "email": "unavailable@example.com",
            "password": "StrongPassword123"
        })
        attendance_app.DeepFace.extract_faces.side_effect = RuntimeError("model unavailable")
        image = io.BytesIO()
        Image.new("RGB", (160, 120), (100, 120, 140)).save(image, format="JPEG")
        image.seek(0)
        response = self.client.post("/api/admin/members", data={
            "full_name": "No Enroll",
            "member_code": "NO-1",
            "face": (image, "face.jpg")
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "liveness_unavailable")
        with attendance_app.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        self.assertEqual(count, 0)
        attendance_app.DeepFace.extract_faces.side_effect = None

    def test_face_embedding_cosine_match(self):
        distance = attendance_app.cosine_distance([1.0, 0.0], [1.0, 0.0])
        self.assertAlmostEqual(distance, 0.0)
        matched, distance = attendance_app.match_embedding([1.0, 0.0], [1.0, 0.0])
        self.assertTrue(matched)
        self.assertAlmostEqual(distance, 0.0)
        matched, _ = attendance_app.match_embedding([1.0, 0.0], [0.0, 1.0])
        self.assertFalse(matched)

    def test_people_table_has_embedding_column(self):
        with attendance_app.connect() as conn:
            columns = [row["name"] for row in conn.execute("PRAGMA table_info(people)")]
        self.assertIn("face_embedding", columns)
        self.assertIn("face_embedding_model", columns)
        self.assertIn("latest_photo_path", columns)

    def test_model_specific_cosine_thresholds(self):
        self.assertEqual(attendance_app.face_cosine_threshold("Facenet512"), 0.30)
        self.assertEqual(attendance_app.face_cosine_threshold("VGG-Face"), 0.40)
        self.assertEqual(attendance_app.face_cosine_threshold("ArcFace"), 0.68)

    def test_health_endpoint(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")

    def test_sqlite_connection_closes_after_context(self):
        with attendance_app.connect() as conn:
            conn.execute("SELECT 1")
        with self.assertRaises(Exception):
            conn.execute("SELECT 1")

    def test_unsafe_static_key_password_recovery_is_disabled(self):
        response = self.client.post("/api/admin/reset-password", json={
            "reset_key": "anything",
            "email": "admin@example.com",
            "new_password": "NewStrongPassword123"
        })
        self.assertEqual(response.status_code, 410)

    def test_signup_validation(self):
        response = self.client.post("/api/org/signup", json={"org_name": "", "email": "", "password": "short"})
        self.assertEqual(response.status_code, 400)

    def test_signup_and_admin_session(self):
        response = self.client.post("/api/org/signup", json={
            "org_name": "Test Organization",
            "email": "admin@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data.get("organization_code"))

        me = self.client.get("/api/admin/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["organization"]["name"], "Test Organization")

        report = self.client.get("/api/admin/report")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.get_json()["member_count"], 0)

    def test_organization_logo_upload_and_branding_lookup(self):
        signup = self.client.post("/api/org/signup", json={
            "org_name": "Brand Test Org",
            "email": "brand@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(signup.status_code, 200)
        code = signup.get_json()["organization_code"]

        buffer = io.BytesIO()
        Image.new("RGBA", (96, 96), (20, 120, 90, 255)).save(buffer, format="PNG")
        buffer.seek(0)
        upload = self.client.post("/api/admin/branding/logo", data={
            "logo": (buffer, "brand.png")
        }, content_type="multipart/form-data")
        self.assertEqual(upload.status_code, 200)
        self.assertTrue(upload.get_json()["logo_url"].endswith(".png"))

        branding = self.client.get("/api/org/branding?code=" + code)
        self.assertEqual(branding.status_code, 200)
        self.assertEqual(branding.get_json()["name"], "Brand Test Org")
        self.assertIsNotNone(branding.get_json()["logo_url"])

        remove = self.client.delete("/api/admin/branding/logo")
        self.assertEqual(remove.status_code, 200)
        self.assertIsNone(self.client.get("/api/org/branding?code=" + code).get_json()["logo_url"])

    def test_work_hours_calendar_report_pairs_checkin_and_checkout(self):
        signup = self.client.post("/api/org/signup", json={
            "org_name": "Calendar Org",
            "email": "calendar@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(signup.status_code, 200)
        with self.client.session_transaction() as sess:
            org_id = sess["org_id"]
        with attendance_app.connect() as conn:
            conn.execute("""INSERT INTO people
                (id,org_id,full_name,member_code,face_path,created_at)
                VALUES(?,?,?,?,?,?)""",
                ("calendar-person", org_id, "Asha", "EMP-1", "unused.jpg", "2026-12-01T00:00:00+05:30"))
            conn.execute("""INSERT INTO attendance(person_id,org_id,event_type,marked_at)
                VALUES(?,?,?,?)""",
                ("calendar-person", org_id, "CHECK_IN", "2026-12-02T09:00:00+05:30"))
            conn.execute("""INSERT INTO attendance(person_id,org_id,event_type,marked_at)
                VALUES(?,?,?,?)""",
                ("calendar-person", org_id, "CHECK_OUT", "2026-12-02T17:30:00+05:30"))
            conn.execute("""INSERT INTO attendance(person_id,org_id,event_type,marked_at)
                VALUES(?,?,?,?)""",
                ("calendar-person", org_id, "CHECK_IN", "2026-12-03T09:15:00+05:30"))
        response = self.client.get("/api/admin/work-hours?start_date=2026-12-01&end_date=2026-12-31")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["employees"][0]["days_worked"], 2)
        self.assertEqual(data["employees"][0]["completed_days"], 1)
        self.assertEqual(data["employees"][0]["total_seconds"], 30600)
        self.assertEqual(data["employees"][0]["incomplete_days"], 1)
        self.assertEqual(len(data["days"]), 2)
        self.assertEqual(data["days"][0]["date"], "2026-12-03")
        self.assertEqual(data["days"][0]["status"], "incomplete")
        self.assertEqual(data["days"][1]["check_in"], "09:00:00")
        self.assertEqual(data["days"][1]["check_out"], "17:30:00")
        self.assertEqual(data["days"][1]["worked_seconds"], 30600)


    def test_worker_photo_endpoint_serves_latest_capture_only(self):
        signup = self.client.post("/api/org/signup", json={
            "org_name": "Latest Photo Org",
            "email": "latest@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(signup.status_code, 200)
        with attendance_app.connect() as conn:
            org_id = conn.execute("SELECT id FROM organizations WHERE code=?",
                                  (signup.get_json()["organization_code"],)).fetchone()["id"]
            conn.execute("""INSERT INTO people
                (id,org_id,full_name,member_code,face_path,created_at,latest_photo_path)
                VALUES(?,?,?,?,?,?,?)""",
                ("latest-person", org_id, "Asha", "LATEST-1", "missing-enrollment.jpg",
                 "2026-12-01T00:00:00+05:30", None))
        first_path = os.path.join(attendance_app.ATTENDANCE_PHOTO_DIR, "first.jpg")
        latest_path = os.path.join(attendance_app.ATTENDANCE_PHOTO_DIR, "latest.jpg")
        Image.new("RGB", (32, 32), (255, 0, 0)).save(first_path, format="JPEG")
        Image.new("RGB", (32, 32), (0, 255, 0)).save(latest_path, format="JPEG")
        with attendance_app.connect() as conn:
            conn.execute("UPDATE people SET latest_photo_path=? WHERE id=?",
                         (latest_path, "latest-person"))
        response = self.client.get("/api/admin/members/latest-person/photo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/jpeg")
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))

    def test_worker_fee_and_payment_tracking(self):
        signup=self.client.post("/api/org/signup",json={"org_name":"Payments Org","email":"pay@example.com","password":"StrongPassword123"})
        self.assertEqual(signup.status_code,200)
        with self.client.session_transaction() as sess: org_id=sess["org_id"]
        with attendance_app.connect() as conn:
            conn.execute("INSERT INTO people(id,org_id,full_name,member_code,face_path,created_at) VALUES(?,?,?,?,?,?)",
                         ("pay-person",org_id,"Asha","PAY-1","unused.jpg","2026-12-01T00:00:00+05:30"))
        fee=self.client.put("/api/admin/members/pay-person/fee",json={"fee":"1200"})
        self.assertEqual(fee.status_code,200)
        paid=self.client.post("/api/admin/members/pay-person/payments",json={"amount":"450","method":"UPI"})
        self.assertEqual(paid.status_code,200)
        report=self.client.get("/api/admin/payments").get_json()
        self.assertEqual(report["members"][0]["fee_paise"],120000)
        self.assertEqual(report["members"][0]["paid_paise"],45000)
        self.assertEqual(report["members"][0]["balance_paise"],75000)
        self.assertEqual(report["members"][0]["status"],"Partially paid")
        over=self.client.post("/api/admin/members/pay-person/payments",json={"amount":"800","method":"Cash"})
        self.assertEqual(over.status_code,400)

    def test_payment_routes_are_organization_scoped(self):
        self.client.post("/api/org/signup",json={"org_name":"First Pay Org","email":"firstpay@example.com","password":"StrongPassword123"})
        with self.client.session_transaction() as sess: org_id=sess["org_id"]
        with attendance_app.connect() as conn:
            conn.execute("INSERT INTO people(id,org_id,full_name,member_code,face_path,created_at) VALUES(?,?,?,?,?,?)",
                         ("private-pay-person",org_id,"Private","P-1","unused.jpg","2026-12-01T00:00:00+05:30"))
        self.client.post("/api/admin/logout")
        self.client.post("/api/org/signup",json={"org_name":"Second Pay Org","email":"secondpay@example.com","password":"StrongPassword123"})
        response=self.client.put("/api/admin/members/private-pay-person/fee",json={"fee":"100"})
        self.assertEqual(response.status_code,404)

    def test_super_admin_dashboard_is_private_and_reports_platform_totals(self):
        self.assertEqual(self.client.get("/api/superadmin/stats").status_code, 401)
        with patch.dict(os.environ, {"SUPER_ADMIN_EMAIL": "owner@example.com", "SUPER_ADMIN_PASSWORD": "a-very-long-test-password-123"}):
            bad = self.client.post("/api/superadmin/login", json={
                "email": "owner@example.com", "password": "wrong-password"
            })
            self.assertEqual(bad.status_code, 401)
            login = self.client.post("/api/superadmin/login", json={
                "email": "owner@example.com", "password": "a-very-long-test-password-123"
            })
            self.assertEqual(login.status_code, 200)
            stats = self.client.get("/api/superadmin/stats")
            self.assertEqual(stats.status_code, 200)
            self.assertEqual(stats.get_json()["totals"]["organizations"], 0)
            self.assertEqual(stats.get_json()["totals"]["members"], 0)
            self.assertEqual(self.client.post("/api/superadmin/logout").status_code, 200)
            self.assertEqual(self.client.get("/api/superadmin/stats").status_code, 401)

    def test_super_admin_requires_render_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.client.post("/api/superadmin/login", json={
                "email": "owner@example.com", "password": "a-very-long-test-password-123"
            })
        self.assertEqual(response.status_code, 503)


    def test_admin_endpoints_require_login(self):
        self.assertEqual(self.client.get("/api/admin/me").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/report").status_code, 401)
        self.assertEqual(self.client.post("/api/admin/members").status_code, 401)

    def test_login_and_logout(self):
        signup = self.client.post("/api/org/signup", json={
            "org_name": "Login Test Org",
            "email": "login@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(signup.status_code, 200)

        self.client.post("/api/admin/logout", json={})
        login = self.client.post("/api/admin/login", json={
            "email": "login@example.com",
            "password": "StrongPassword123"
        })
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/me").status_code, 200)

        logout = self.client.post("/api/admin/logout", json={})
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/me").status_code, 401)

    def test_invalid_login(self):
        response = self.client.post("/api/admin/login", json={
            "email": "missing@example.com",
            "password": "wrong"
        })
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
