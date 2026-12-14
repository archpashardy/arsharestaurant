
import os
import tempfile
import unittest
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from app import create_app
from database import get_connection


class ReservationTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "reservations.db")

        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-reservation-secret-key",
            "DATABASE": self.db_path,
            "WTF_CSRF_ENABLED": False,
            "SESSION_COOKIE_SECURE": False,
        })

        self.client = self.app.test_client()

        conn = get_connection(self.db_path)

        try:
            conn.execute(
                "INSERT OR IGNORE INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "reservation-admin-test",
                    generate_password_hash("Admin-Password-2026!"),
                    "ADMIN"
                )
            )

            conn.execute(
                "INSERT OR IGNORE INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "reservation-staff-test",
                    generate_password_hash("Staff-Password-2026!"),
                    "USER"
                )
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

    def create_booking(
        self,
        guest_count=2,
        customer_name="Budi Santoso",
        ordering_mode="AT_RESTAURANT",
        extra_data=None,
    ):
        booking_date = (
            date.today() + timedelta(days=1)
        ).isoformat()

        data = {
            "customer_name": customer_name,
            "reservation_date": booking_date,
            "reservation_time": "18:00",
            "guest_count": str(guest_count),
            "ordering_mode": ordering_mode,
        }
        if extra_data:
            data.update(extra_data)

        return self.client.post(
            "/reservations",
            data=data,
            follow_redirects=True
        )

    def get_reservations(self):
        conn = get_connection(self.db_path)

        try:
            return conn.execute(
                "SELECT * FROM reservations ORDER BY id"
            ).fetchall()
        finally:
            conn.close()

    def test_user_can_create_own_pending_reservation(self):
        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )

        response = self.create_booking(customer_name="Tamu Staff")

        self.assertEqual(response.status_code, 200)
        reservations = self.get_reservations()
        self.assertEqual(len(reservations), 1)
        self.assertEqual(reservations[0]["customer_name"], "Tamu Staff")
        self.assertEqual(reservations[0]["status"], "PENDING")

    def test_user_only_sees_own_reservations(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        self.create_booking(customer_name="Reservasi Rahasia Admin")

        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )
        self.create_booking(customer_name="Reservasi Milik Staff")

        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Reservasi Milik Staff", dashboard.data)
        self.assertNotIn(b"Reservasi Rahasia Admin", dashboard.data)

    def test_user_cannot_approve_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        self.create_booking()
        reservation = self.get_reservations()[0]

        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )

        response = self.client.post(
            f"/reservations/{reservation['id']}/status",
            data={"status": "APPROVED"}
        )

        self.assertEqual(response.status_code, 403)

        reservations = self.get_reservations()
        self.assertEqual(reservations[0]["status"], "PENDING")

    def test_admin_can_approve_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        self.create_booking()
        reservation = self.get_reservations()[0]

        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        response = self.client.post(
            f"/reservations/{reservation['id']}/status",
            data={"status": "APPROVED"},
            follow_redirects=True
        )

        self.assertEqual(response.status_code, 200)

        reservations = self.get_reservations()
        self.assertEqual(reservations[0]["status"], "APPROVED")

    def test_past_reservation_date_is_rejected(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        past_date = (
            date.today() - timedelta(days=1)
        ).isoformat()

        response = self.client.post(
            "/reservations",
            data={
                "reservation_date": past_date,
                "reservation_time": "18:00",
                "guest_count": "2"
            },
            follow_redirects=True
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.get_reservations()), 0)
        self.assertIn(
            "Data reservasi tidak valid.".encode(),
            response.data
        )

    def test_guest_count_out_of_range_is_rejected(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        response = self.create_booking(guest_count=9)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.get_reservations()), 0)
        self.assertIn(
            "Data reservasi tidak valid.".encode(),
            response.data
        )

    def test_invalid_reservation_time_is_rejected(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        future_date = (
            date.today() + timedelta(days=1)
        ).isoformat()

        response = self.client.post(
            "/reservations",
            data={
                "reservation_date": future_date,
                "reservation_time": "23:00",
                "guest_count": "2"
            },
            follow_redirects=True
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.get_reservations()), 0)

    def test_preorder_calculates_total_from_server_menu(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )

        conn = get_connection(self.db_path)
        try:
            menu_item = conn.execute(
                "SELECT id, price FROM menu_items WHERE active = 1 ORDER BY id LIMIT 1"
            ).fetchone()
        finally:
            conn.close()

        response = self.create_booking(
            ordering_mode="PREORDER",
            extra_data={f"quantity_{menu_item['id']}": "3"},
        )

        self.assertEqual(response.status_code, 200)
        reservations = self.get_reservations()
        self.assertEqual(len(reservations), 1)

        conn = get_connection(self.db_path)
        try:
            preorder = conn.execute(
                "SELECT ordering_mode, total FROM preorders WHERE reservation_id = ?",
                (reservations[0]["id"],),
            ).fetchone()
        finally:
            conn.close()

        self.assertEqual(preorder["ordering_mode"], "PREORDER")
        self.assertEqual(preorder["total"], menu_item["price"] * 3)

    def test_preorder_saves_valid_menu_options(self):
        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )

        conn = get_connection(self.db_path)
        try:
            food = conn.execute(
                "SELECT id FROM menu_items WHERE category != 'Drink' AND active = 1 ORDER BY id LIMIT 1"
            ).fetchone()
            drink = conn.execute(
                "SELECT id FROM menu_items WHERE category = 'Drink' AND active = 1 ORDER BY id LIMIT 1"
            ).fetchone()
        finally:
            conn.close()

        response = self.create_booking(
            ordering_mode="PREORDER",
            extra_data={
                f"quantity_{food['id']}": "2",
                f"option_{food['id']}": "Pedas",
                f"quantity_{drink['id']}": "1",
                f"option_{drink['id']}": "Hot",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Pedas", response.data)
        self.assertIn(b"Hot", response.data)

        conn = get_connection(self.db_path)
        try:
            saved_options = {
                row["item_option"]
                for row in conn.execute("SELECT item_option FROM preorder_items").fetchall()
            }
        finally:
            conn.close()

        self.assertEqual(saved_options, {"Pedas", "Hot"})

    def test_preorder_rejects_invalid_menu_option(self):
        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )

        conn = get_connection(self.db_path)
        try:
            food = conn.execute(
                "SELECT id FROM menu_items WHERE category != 'Drink' AND active = 1 ORDER BY id LIMIT 1"
            ).fetchone()
        finally:
            conn.close()

        response = self.create_booking(
            ordering_mode="PREORDER",
            extra_data={
                f"quantity_{food['id']}": "1",
                f"option_{food['id']}": "Hot",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.get_reservations()), 0)

    def test_admin_can_delete_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        self.create_booking()
        reservation = self.get_reservations()[0]

        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        response = self.client.post(
            f"/reservations/{reservation['id']}/delete",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.get_reservations()), 0)

    def test_user_cannot_delete_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        self.create_booking()
        reservation = self.get_reservations()[0]

        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )
        response = self.client.post(
            f"/reservations/{reservation['id']}/delete",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(self.get_reservations()), 1)

    def test_user_cannot_edit_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        self.create_booking(customer_name="Nama Awal")
        reservation = self.get_reservations()[0]

        self.login(
            "reservation-staff-test",
            "Staff-Password-2026!"
        )
        new_date = (date.today() + timedelta(days=2)).isoformat()
        response = self.client.post(
            f"/reservations/{reservation['id']}/edit",
            data={
                "customer_name": "Tidak Boleh Diubah",
                "reservation_date": new_date,
                "reservation_time": "19:00",
                "guest_count": "4",
                "ordering_mode": "AT_RESTAURANT",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 403)
        unchanged = self.get_reservations()[0]
        self.assertEqual(unchanged["customer_name"], "Nama Awal")

    def test_admin_can_edit_reservation(self):
        self.login(
            "reservation-admin-test",
            "Admin-Password-2026!"
        )
        self.create_booking(customer_name="Nama Awal", guest_count=2)
        reservation = self.get_reservations()[0]

        new_date = (date.today() + timedelta(days=2)).isoformat()
        response = self.client.post(
            f"/reservations/{reservation['id']}/edit",
            data={
                "customer_name": "Diedit Admin",
                "reservation_date": new_date,
                "reservation_time": "20:00",
                "guest_count": "6",
                "ordering_mode": "AT_RESTAURANT",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        updated = self.get_reservations()[0]
        self.assertEqual(updated["customer_name"], "Diedit Admin")
        self.assertEqual(updated["reservation_date"], new_date)
        self.assertEqual(updated["reservation_time"], "20:00")
        self.assertEqual(updated["guest_count"], 6)


if __name__ == "__main__":
    unittest.main()
