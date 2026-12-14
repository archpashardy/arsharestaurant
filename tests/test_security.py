
import os
import tempfile
import unittest

from werkzeug.security import generate_password_hash

from app import create_app
from database import get_connection


class SecurityTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "test.db")

        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret-not-for-production",
            "DATABASE": self.db_path,
            "WTF_CSRF_ENABLED": False,
            "SESSION_COOKIE_SECURE": False,
        })

        self.client = self.app.test_client()

        conn = get_connection(self.db_path)

        try:
            test_users = [
                (
                    "security-admin-test",
                    generate_password_hash("Admin-Password-2026!"),
                    "ADMIN"
                ),
                (
                    "security-staff-test",
                    generate_password_hash("Staff-Password-2026!"),
                    "USER"
                )
            ]

            for username, password_hash, role in test_users:
                conn.execute(
                    """
                    INSERT INTO users(username, password_hash, role)
                    VALUES (?, ?, ?)
                    ON CONFLICT(username) DO UPDATE SET
                        password_hash = excluded.password_hash,
                        role = excluded.role
                    """,
                    (username, password_hash, role)
                )

            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        self.client = None
        self.app = None
        self.temp.cleanup()

    def login(self, username, password):
        return self.client.post(
            "/login",
            data={
                "username": username,
                "password": password
            },
            follow_redirects=True
        )

    def test_login_success(self):
        response = self.login(
            "security-admin-test",
            "Admin-Password-2026!"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Arsha Restaurant", response.data)
        self.assertIn(b"Dashboard", response.data)

    def test_wrong_password_rejected(self):
        response = self.login(
            "security-admin-test",
            "wrong-password"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Username atau password salah".encode(),
            response.data
        )

        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)

    def test_user_cannot_access_admin(self):
        self.login(
            "security-staff-test",
            "Staff-Password-2026!"
        )

        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 403)

    def test_user_can_read_and_create_order(self):
        self.login(
            "security-staff-test",
            "Staff-Password-2026!"
        )

        # USER can access the order page.
        read_response = self.client.get("/orders")
        self.assertEqual(read_response.status_code, 200)

        # USER can create their own order.
        response = self.client.post(
            "/orders",
            json={
                "customer_name": "A",
                "food_name": "Nasi",
                "quantity": 1,
                "price": 10000
            }
        )

        self.assertEqual(response.status_code, 201)

    def test_admin_can_create_and_read_order(self):
        self.login(
            "security-admin-test",
            "Admin-Password-2026!"
        )

        created = self.client.post(
            "/orders",
            json={
                "customer_name": "A",
                "food_name": "Nasi",
                "quantity": 2,
                "price": 10000
            }
        )

        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.get_json()["total"], 20000)

        self.assertEqual(
            len(self.client.get("/orders").get_json()),
            1
        )

    def test_health_and_security_headers(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers.get("X-Frame-Options"),
            "DENY"
        )
        self.assertEqual(
            response.headers.get("X-Content-Type-Options"),
            "nosniff"
        )

    def test_secret_management_no_hardcoded_credentials(self):
        base_dir = os.path.dirname(os.path.dirname(__file__))

        with open(
            os.path.join(base_dir, "app.py"),
            encoding="utf-8"
        ) as fh:
            app_source = fh.read()

        self.assertIn(
            'os.environ.get("SECRET_KEY"',
            app_source
        )
        self.assertNotIn(
            'password = "admin',
            app_source.lower()
        )

        with open(
            os.path.join(base_dir, ".dockerignore"),
            encoding="utf-8"
        ) as fh:
            dockerignore = fh.read()

        self.assertIn(".env", dockerignore)
        self.assertIn("*.db", dockerignore)

    def test_container_non_root_and_hardening_config(self):
        base_dir = os.path.dirname(os.path.dirname(__file__))

        with open(
            os.path.join(base_dir, "Dockerfile"),
            encoding="utf-8"
        ) as fh:
            dockerfile = fh.read()

        self.assertIn("USER 10001:10001", dockerfile)

        with open(
            os.path.join(base_dir, "compose.yaml"),
            encoding="utf-8"
        ) as fh:
            compose = fh.read()

        self.assertIn("read_only: true", compose)
        self.assertIn("no-new-privileges:true", compose)
        self.assertIn("ALL", compose)


if __name__ == "__main__":
    unittest.main()
