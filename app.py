
import logging
import os
import sqlite3
from datetime import date
from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

from database import create_table, get_connection, init_security_tables


ALLOWED_RESERVATION_TIMES = {
    f"{hour:02d}:00" for hour in range(10, 22)
}
VALID_ROLES = {"ADMIN", "USER"}
VALID_ORDERING_MODES = {"PREORDER", "AT_RESTAURANT"}
DRINK_CATEGORIES = {"drink", "drinks", "beverage", "beverages", "minuman"}
DRINK_OPTIONS = ("Ice", "Hot")
FOOD_OPTIONS = ("Tidak Pedas", "Pedas")


def get_menu_item_options(category):
    if (category or "").strip().lower() in DRINK_CATEGORIES:
        return DRINK_OPTIONS
    return FOOD_OPTIONS


def create_app(test_config=None):
    app = Flask(__name__)

    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", ""),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(
            os.environ.get("COOKIE_SECURE", "false").lower() == "true"
        ),
        PERMANENT_SESSION_LIFETIME=60 * 60,
        WTF_CSRF_TIME_LIMIT=3600,
        MAX_CONTENT_LENGTH=1024 * 1024,
        DATABASE=os.environ.get("DB_PATH", "restaurant.db"),
    )

    if test_config:
        app.config.update(test_config)

    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY environment variable is required")

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    logger = logging.getLogger("restaurant_app")

    CSRFProtect(app)

    create_table(app.config["DATABASE"])
    init_security_tables(app.config["DATABASE"])

    _bootstrap_user(
        app.config["DATABASE"],
        os.environ.get("ADMIN_USERNAME"),
        os.environ.get("ADMIN_PASSWORD"),
        "ADMIN",
    )
    _bootstrap_user(
        app.config["DATABASE"],
        os.environ.get("USER_USERNAME"),
        os.environ.get("USER_PASSWORD"),
        "USER",
    )

    def db():
        return get_connection(app.config["DATABASE"])

    # ---------------------------------------------------------
    # Authentication and authorization
    # ---------------------------------------------------------

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                if request.path.startswith("/api/") or request.is_json:
                    return jsonify({"message": "Authentication required"}), 401
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def roles_required(*roles):
        def decorator(view):
            @wraps(view)
            @login_required
            def wrapped(*args, **kwargs):
                if session.get("role") not in roles:
                    logger.warning(
                        "authorization_denied username=%s path=%s",
                        session.get("username"),
                        request.path,
                    )
                    if request.path.startswith("/api/") or request.is_json:
                        return jsonify({"message": "Access denied"}), 403
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    # ---------------------------------------------------------
    # Security headers
    # ---------------------------------------------------------

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'",
        )
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ---------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------

    def parse_menu_quantities(conn):
        active_menu = conn.execute("""
            SELECT id, name, price, category
            FROM menu_items
            WHERE active = 1
            ORDER BY id
        """).fetchall()

        selected = []
        total = 0

        for item in active_menu:
            raw_quantity = request.form.get(
                f"quantity_{item['id']}", "0"
            )

            try:
                quantity = int(raw_quantity)
            except (TypeError, ValueError):
                raise ValueError("Invalid menu quantity")

            if not 0 <= quantity <= 20:
                raise ValueError("Invalid menu quantity")

            if quantity:
                allowed_options = get_menu_item_options(item["category"])
                raw_option = request.form.get(
                    f"option_{item['id']}", ""
                ).strip()
                item_option = raw_option or allowed_options[0]

                if item_option not in allowed_options:
                    raise ValueError("Invalid menu option")

                subtotal = int(item["price"]) * quantity
                selected.append({
                    "id": item["id"],
                    "name": item["name"],
                    "option": item_option,
                    "price": item["price"],
                    "quantity": quantity,
                    "subtotal": subtotal,
                })
                total += subtotal

        if not selected:
            raise ValueError("Select at least one menu item")

        return selected, total

    def save_preorder_items(conn, preorder_id, items):
        for item in items:
            conn.execute("""
                INSERT INTO preorder_items (
                    preorder_id,
                    menu_item_id,
                    food_name,
                    item_option,
                    quantity,
                    unit_price,
                    subtotal
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                preorder_id,
                item["id"],
                item["name"],
                item.get("option", ""),
                item["quantity"],
                item["price"],
                item["subtotal"],
            ))

    def find_available_table(
        conn, reservation_date, reservation_time, exclude_id=None
    ):
        for table_number in range(1, 11):
            query = """
                SELECT id
                FROM reservations
                WHERE reservation_date = ?
                  AND reservation_time = ?
                  AND table_number = ?
                  AND status IN ('PENDING', 'APPROVED')
            """
            params = [
                reservation_date,
                reservation_time,
                table_number,
            ]

            if exclude_id is not None:
                query += " AND id != ?"
                params.append(exclude_id)

            query += " LIMIT 1"

            occupied = conn.execute(query, params).fetchone()
            if occupied is None:
                return table_number

        return None

    # ---------------------------------------------------------
    # Health
    # ---------------------------------------------------------

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"}), 200

    # ---------------------------------------------------------
    # Dashboard
    # ---------------------------------------------------------

    @app.get("/")
    @login_required
    def home():
        conn = db()

        try:
            is_admin = session.get("role") == "ADMIN"

            # ADMIN sees all orders.
            # USER sees only orders belonging to their account.
            if is_admin:
                orders = conn.execute("""
                    SELECT *
                    FROM orders
                    ORDER BY id DESC
                """).fetchall()
            else:
                orders = conn.execute("""
                    SELECT *
                    FROM orders
                    WHERE user_id = ?
                    ORDER BY id DESC
                """, (session["user_id"],)).fetchall()

            # Global metrics: identical for ADMIN and USER.
            metrics = {
                "orders": conn.execute("""
                    SELECT COUNT(*)
                    FROM preorders
                    WHERE ordering_mode = 'PREORDER'
                """).fetchone()[0],

                "portions": conn.execute("""
                    SELECT COALESCE(SUM(pi.quantity), 0)
                    FROM preorder_items pi
                    JOIN preorders p ON p.id = pi.preorder_id
                    WHERE p.ordering_mode = 'PREORDER'
                """).fetchone()[0],

                "table_hours": conn.execute("""
                    SELECT COALESCE(SUM(hours), 0)
                    FROM table_usage
                """).fetchone()[0],
            }

            
            # ADMIN sees all reservations.
            # USER sees only reservations created by their account.
            if is_admin:
                reservation_rows = conn.execute("""
                    SELECT
                        r.*,
                        u.username,
                        p.ordering_mode,
                        p.total AS preorder_total,
                        p.status AS preorder_status
                    FROM reservations r
                    JOIN users u ON u.id = r.user_id
                    LEFT JOIN preorders p ON p.reservation_id = r.id
                    ORDER BY r.reservation_date DESC,
                             r.reservation_time DESC,
                             r.id DESC
                """).fetchall()

                recent_preorders = conn.execute("""
                    SELECT
                        pi.id,
                        r.id AS reservation_id,
                        r.customer_name,
                        r.reservation_date,
                        r.reservation_time,
                        pi.food_name,
                        pi.item_option,
                        pi.quantity,
                        pi.unit_price,
                        pi.subtotal,
                        p.status
                    FROM preorder_items pi
                    JOIN preorders p ON p.id = pi.preorder_id
                    JOIN reservations r ON r.id = p.reservation_id
                    WHERE p.ordering_mode = 'PREORDER'
                    ORDER BY pi.id DESC
                """).fetchall()

            else:
                reservation_rows = conn.execute("""
                    SELECT
                        r.*,
                        u.username,
                        p.ordering_mode,
                        p.total AS preorder_total,
                        p.status AS preorder_status
                    FROM reservations r
                    JOIN users u ON u.id = r.user_id
                    LEFT JOIN preorders p ON p.reservation_id = r.id
                    WHERE r.user_id = ?
                    ORDER BY r.reservation_date DESC,
                             r.reservation_time DESC,
                             r.id DESC
                """, (session["user_id"],)).fetchall()

                recent_preorders = conn.execute("""
                    SELECT
                        pi.id,
                        r.id AS reservation_id,
                        r.customer_name,
                        r.reservation_date,
                        r.reservation_time,
                        pi.food_name,
                        pi.item_option,
                        pi.quantity,
                        pi.unit_price,
                        pi.subtotal,
                        p.status
                    FROM preorder_items pi
                    JOIN preorders p ON p.id = pi.preorder_id
                    JOIN reservations r ON r.id = p.reservation_id
                    WHERE p.ordering_mode = 'PREORDER'
                      AND r.user_id = ?
                    ORDER BY pi.id DESC
                """, (session["user_id"],)).fetchall()

            reservations = []

            for row in reservation_rows:
                reservation = dict(row)

                items = conn.execute("""
                    SELECT food_name, item_option, quantity,
                           unit_price, subtotal
                    FROM preorder_items
                    WHERE preorder_id = (
                        SELECT id
                        FROM preorders
                        WHERE reservation_id = ?
                        LIMIT 1
                    )
                    ORDER BY id
                """, (reservation["id"],)).fetchall()

                reservation["items"] = [
                    dict(item) for item in items
                ]
                reservations.append(reservation)

            raw_menu_items = conn.execute("""
                SELECT id, name, price, category
                FROM menu_items
                WHERE active = 1
                ORDER BY category, name
            """).fetchall()

            menu_items = [
                {
                    **dict(item),
                    "options": get_menu_item_options(item["category"]),
                }
                for item in raw_menu_items
            ]

        finally:
            conn.close()

        return render_template(
            "dashboard.html",
            orders=orders,
            metrics=metrics,
            reservations=reservations,
            menu_items=menu_items,
            recent_preorders=recent_preorders,
            now_date=date.today().isoformat(),
        )


    # ---------------------------------------------------------
    # Login and logout
    # ---------------------------------------------------------

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")

            conn = db()
            try:
                user = conn.execute("""
                    SELECT *
                    FROM users
                    WHERE username = ?
                      AND active = 1
                """, (username,)).fetchone()
            finally:
                conn.close()

            if user and check_password_hash(
                user["password_hash"], password
            ):
                session.clear()
                session.permanent = True
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                session["role"] = user["role"]

                logger.info(
                    "login_success username=%s role=%s",
                    username,
                    user["role"],
                )
                return redirect(url_for("home"))

            logger.warning("login_failed username=%s", username)
            flash("Username atau password salah.", "error")

        return render_template("login.html")

    @app.post("/logout")
    @login_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---------------------------------------------------------
    # ADMIN user management
    # ---------------------------------------------------------

    @app.get("/admin")
    @roles_required("ADMIN")
    def admin():
        conn = db()
        try:
            users = conn.execute("""
                SELECT id, username, role, active
                FROM users
                ORDER BY id
            """).fetchall()

            admin_menu_items = conn.execute("""
                SELECT id, name, price, category, active
                FROM menu_items
                ORDER BY id DESC
            """).fetchall()
        finally:
            conn.close()

        return render_template(
            "admin.html",
            users=users,
            admin_menu_items=admin_menu_items,
        )

    @app.post("/admin/users")
    @roles_required("ADMIN")
    def add_user():
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "USER")

        if (
            not 3 <= len(username) <= 50
            or len(password) < 12
            or role not in VALID_ROLES
        ):
            flash(
                "Username harus 3–50 karakter, password minimal "
                "12 karakter, dan role harus valid.",
                "error",
            )
            return redirect(url_for("admin"))

        conn = db()
        try:
            conn.execute("""
                INSERT INTO users (username, password_hash, role)
                VALUES (?, ?, ?)
            """, (username, generate_password_hash(password), role))
            conn.commit()
            flash("User berhasil dibuat.", "success")
        except sqlite3.IntegrityError:
            conn.rollback()
            flash("Username sudah digunakan.", "error")
        finally:
            conn.close()

        return redirect(url_for("admin"))

    # ---------------------------------------------------------
    # ADMIN menu management
    # ---------------------------------------------------------

    @app.post("/admin/menu")
    @roles_required("ADMIN")
    def add_menu_item():
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()

        try:
            price = int(request.form.get("price", "0"))
            if (
                not 2 <= len(name) <= 100
                or not 2 <= len(category) <= 50
                or not 1 <= price <= 100_000_000
            ):
                raise ValueError
        except (TypeError, ValueError):
            flash("Data menu tidak valid.", "error")
            return redirect(url_for("admin"))

        conn = db()
        try:
            conn.execute("""
                INSERT INTO menu_items (name, price, category, active)
                VALUES (?, ?, ?, 1)
            """, (name, price, category))
            conn.commit()
            flash("Menu berhasil ditambahkan.", "success")
        except sqlite3.Error:
            conn.rollback()
            logger.exception("menu_creation_failed")
            flash("Menu gagal ditambahkan.", "error")
        finally:
            conn.close()

        return redirect(url_for("admin"))

    @app.post("/admin/menu/<int:menu_id>/edit")
    @roles_required("ADMIN")
    def edit_menu_item(menu_id):
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()

        try:
            price = int(request.form.get("price", "0"))
            if (
                not 2 <= len(name) <= 100
                or not 2 <= len(category) <= 50
                or not 1 <= price <= 100_000_000
            ):
                raise ValueError
        except (TypeError, ValueError):
            flash("Data menu tidak valid.", "error")
            return redirect(url_for("admin"))

        conn = db()
        try:
            cursor = conn.execute("""
                UPDATE menu_items
                SET name = ?, category = ?, price = ?
                WHERE id = ?
            """, (name, category, price, menu_id))
            conn.commit()

            if cursor.rowcount:
                flash("Menu berhasil diperbarui.", "success")
            else:
                flash("Menu tidak ditemukan.", "error")
        except sqlite3.Error:
            conn.rollback()
            logger.exception("menu_update_failed")
            flash("Menu gagal diperbarui.", "error")
        finally:
            conn.close()

        return redirect(url_for("admin"))

    @app.post("/admin/menu/<int:menu_id>/toggle")
    @roles_required("ADMIN")
    def toggle_menu_item(menu_id):
        conn = db()
        try:
            cursor = conn.execute("""
                UPDATE menu_items
                SET active = CASE WHEN active = 1 THEN 0 ELSE 1 END
                WHERE id = ?
            """, (menu_id,))
            conn.commit()

            if cursor.rowcount:
                flash("Status menu berhasil diubah.", "success")
            else:
                flash("Menu tidak ditemukan.", "error")
        except sqlite3.Error:
            conn.rollback()
            logger.exception("menu_toggle_failed")
            flash("Status menu gagal diubah.", "error")
        finally:
            conn.close()

        return redirect(url_for("admin"))

    # ---------------------------------------------------------
    # Create reservation and preorder
    # ADMIN and USER can submit their own reservation.
    # ---------------------------------------------------------

    @app.post("/reservations")
    @roles_required("ADMIN", "USER")
    def create_reservation():
        customer_name = request.form.get(
            "customer_name", ""
        ).strip()
        reservation_date = request.form.get(
            "reservation_date", ""
        ).strip()
        reservation_time = request.form.get(
            "reservation_time", ""
        ).strip()
        ordering_mode = request.form.get(
            "ordering_mode", ""
        ).strip()

        try:
            guest_count = int(
                request.form.get("guest_count", "0")
            )
            selected_date = date.fromisoformat(reservation_date)

            if not 2 <= len(customer_name) <= 100:
                raise ValueError
            if selected_date < date.today():
                raise ValueError
            if reservation_time not in ALLOWED_RESERVATION_TIMES:
                raise ValueError
            if not 1 <= guest_count <= 8:
                raise ValueError
            if ordering_mode not in VALID_ORDERING_MODES:
                raise ValueError
        except (TypeError, ValueError):
            flash("Data reservasi tidak valid.", "error")
            return redirect(url_for("home"))

        conn = db()
        reservation_id = None
        available_table = None
        total = 0

        try:
            conn.execute("BEGIN IMMEDIATE")

            requested_items = []
            if ordering_mode == "PREORDER":
                requested_items, total = parse_menu_quantities(conn)

            available_table = find_available_table(
                conn, reservation_date, reservation_time
            )

            if available_table is None:
                conn.rollback()
                flash(
                    "Semua meja sudah dipesan pada jam tersebut.",
                    "error",
                )
                return redirect(url_for("home"))

            cursor = conn.execute("""
                INSERT INTO reservations (
                    user_id, customer_name, reservation_date,
                    reservation_time, guest_count, table_number
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                session["user_id"],
                customer_name,
                reservation_date,
                reservation_time,
                guest_count,
                available_table,
            ))
            reservation_id = cursor.lastrowid

            cursor = conn.execute("""
                INSERT INTO preorders (
                    reservation_id, ordering_mode, total
                )
                VALUES (?, ?, ?)
            """, (reservation_id, ordering_mode, total))
            preorder_id = cursor.lastrowid

            if ordering_mode == "PREORDER":
                save_preorder_items(
                    conn, preorder_id, requested_items
                )

            conn.commit()

        except (TypeError, ValueError):
            conn.rollback()
            flash(
                "Jumlah menu tidak valid atau belum ada menu yang dipilih.",
                "error",
            )
            return redirect(url_for("home"))
        except sqlite3.Error:
            conn.rollback()
            logger.exception("reservation_creation_failed")
            flash("Reservasi gagal disimpan. Coba lagi.", "error")
            return redirect(url_for("home"))
        finally:
            conn.close()

        logger.info(
            "reservation_created user=%s reservation=%s table=%s mode=%s",
            session.get("username"),
            reservation_id,
            available_table,
            ordering_mode,
        )

        if ordering_mode == "PREORDER":
            flash(
                f"Reservasi berhasil diajukan. Meja {available_table}. "
                f"Total pre-order Rp{total:,}. Menunggu konfirmasi ADMIN.",
                "success",
            )
        else:
            flash(
                f"Reservasi berhasil diajukan. Meja {available_table}. "
                "Pesanan makanan dilakukan di restoran.",
                "success",
            )

        return redirect(url_for("home"))

    # ---------------------------------------------------------
    # Reservation approval and rejection: ADMIN only
    # ---------------------------------------------------------

    @app.post("/reservations/<int:reservation_id>/status")
    @roles_required("ADMIN")
    def update_reservation_status(reservation_id):
        status = request.form.get("status", "").strip()

        if status not in {"APPROVED", "REJECTED"}:
            flash("Status reservasi tidak valid.", "error")
            return redirect(url_for("home"))

        conn = db()
        try:
            conn.execute("BEGIN IMMEDIATE")

            reservation = conn.execute("""
                SELECT *
                FROM reservations
                WHERE id = ?
            """, (reservation_id,)).fetchone()

            if reservation is None:
                conn.rollback()
                flash("Reservasi tidak ditemukan.", "error")
                return redirect(url_for("home"))

            if status == "APPROVED":
                conflict = conn.execute("""
                    SELECT id
                    FROM reservations
                    WHERE reservation_date = ?
                      AND reservation_time = ?
                      AND table_number = ?
                      AND status IN ('PENDING', 'APPROVED')
                      AND id != ?
                    LIMIT 1
                """, (
                    reservation["reservation_date"],
                    reservation["reservation_time"],
                    reservation["table_number"],
                    reservation_id,
                )).fetchone()

                if conflict:
                    conn.rollback()
                    flash(
                        "Meja memiliki reservasi aktif lain pada slot ini.",
                        "error",
                    )
                    return redirect(url_for("home"))

            conn.execute("""
                UPDATE reservations
                SET status = ?
                WHERE id = ?
            """, (status, reservation_id))

            conn.execute("""
                UPDATE preorders
                SET status = ?
                WHERE reservation_id = ?
            """, (status, reservation_id))

            conn.commit()

        except sqlite3.Error:
            conn.rollback()
            logger.exception("reservation_status_update_failed")
            flash("Status reservasi gagal diperbarui.", "error")
            return redirect(url_for("home"))
        finally:
            conn.close()

        logger.info(
            "reservation_status_updated id=%s status=%s by=%s",
            reservation_id,
            status,
            session.get("username"),
        )
        flash(
            f"Status reservasi dan pre-order berhasil diubah menjadi {status}.",
            "success",
        )
        return redirect(url_for("home"))

    # ---------------------------------------------------------
    # Edit reservation and preorder: ADMIN only
    # ---------------------------------------------------------

    @app.post("/reservations/<int:reservation_id>/edit")
    @roles_required("ADMIN")
    def edit_reservation(reservation_id):
        customer_name = request.form.get(
            "customer_name", ""
        ).strip()
        reservation_date = request.form.get(
            "reservation_date", ""
        ).strip()
        reservation_time = request.form.get(
            "reservation_time", ""
        ).strip()
        ordering_mode = request.form.get(
            "ordering_mode", ""
        ).strip()

        try:
            guest_count = int(
                request.form.get("guest_count", "0")
            )
            selected_date = date.fromisoformat(reservation_date)

            if not 2 <= len(customer_name) <= 100:
                raise ValueError
            if selected_date < date.today():
                raise ValueError
            if reservation_time not in ALLOWED_RESERVATION_TIMES:
                raise ValueError
            if not 1 <= guest_count <= 8:
                raise ValueError
            if ordering_mode not in VALID_ORDERING_MODES:
                raise ValueError
        except (TypeError, ValueError):
            flash("Data perubahan reservasi tidak valid.", "error")
            return redirect(url_for("home"))

        conn = db()
        available_table = None

        try:
            conn.execute("BEGIN IMMEDIATE")

            reservation = conn.execute("""
                SELECT *
                FROM reservations
                WHERE id = ?
            """, (reservation_id,)).fetchone()

            if reservation is None:
                conn.rollback()
                flash("Reservasi tidak ditemukan.", "error")
                return redirect(url_for("home"))

            requested_items = []
            total = 0

            if ordering_mode == "PREORDER":
                requested_items, total = parse_menu_quantities(conn)

            available_table = find_available_table(
                conn,
                reservation_date,
                reservation_time,
                exclude_id=reservation_id,
            )

            if available_table is None:
                conn.rollback()
                flash(
                    "Semua meja sudah dipesan pada tanggal dan jam tersebut.",
                    "error",
                )
                return redirect(url_for("home"))

            conn.execute("""
                UPDATE reservations
                SET customer_name = ?,
                    reservation_date = ?,
                    reservation_time = ?,
                    guest_count = ?,
                    table_number = ?
                WHERE id = ?
            """, (
                customer_name,
                reservation_date,
                reservation_time,
                guest_count,
                available_table,
                reservation_id,
            ))

            preorder = conn.execute("""
                SELECT id
                FROM preorders
                WHERE reservation_id = ?
                LIMIT 1
            """, (reservation_id,)).fetchone()

            if preorder:
                preorder_id = preorder["id"]

                conn.execute("""
                    UPDATE preorders
                    SET ordering_mode = ?, total = ?
                    WHERE id = ?
                """, (ordering_mode, total, preorder_id))

                conn.execute("""
                    DELETE FROM preorder_items
                    WHERE preorder_id = ?
                """, (preorder_id,))
            else:
                cursor = conn.execute("""
                    INSERT INTO preorders (
                        reservation_id, ordering_mode, total
                    )
                    VALUES (?, ?, ?)
                """, (reservation_id, ordering_mode, total))
                preorder_id = cursor.lastrowid

            if ordering_mode == "PREORDER":
                save_preorder_items(
                    conn, preorder_id, requested_items
                )

            conn.commit()

        except (TypeError, ValueError):
            conn.rollback()
            flash(
                "Jumlah menu atau data reservasi tidak valid.",
                "error",
            )
            return redirect(url_for("home"))
        except sqlite3.Error:
            conn.rollback()
            logger.exception("reservation_update_failed")
            flash("Reservasi gagal diperbarui.", "error")
            return redirect(url_for("home"))
        finally:
            conn.close()

        logger.info(
            "reservation_updated id=%s by=%s table=%s",
            reservation_id,
            session.get("username"),
            available_table,
        )
        flash(
            f"Reservasi berhasil diperbarui. Meja {available_table}.",
            "success",
        )
        return redirect(url_for("home"))

    # ---------------------------------------------------------
    # Delete reservation and preorder: ADMIN only
    # ---------------------------------------------------------

    @app.post("/reservations/<int:reservation_id>/delete")
    @roles_required("ADMIN")
    def delete_reservation(reservation_id):
        conn = db()

        try:
            conn.execute("BEGIN IMMEDIATE")

            reservation = conn.execute("""
                SELECT id
                FROM reservations
                WHERE id = ?
            """, (reservation_id,)).fetchone()

            if reservation is None:
                conn.rollback()
                flash("Reservasi tidak ditemukan.", "error")
                return redirect(url_for("home"))

            preorder = conn.execute("""
                SELECT id
                FROM preorders
                WHERE reservation_id = ?
            """, (reservation_id,)).fetchone()

            if preorder:
                conn.execute("""
                    DELETE FROM preorder_items
                    WHERE preorder_id = ?
                """, (preorder["id"],))

                conn.execute("""
                    DELETE FROM preorders
                    WHERE id = ?
                """, (preorder["id"],))

            conn.execute("""
                DELETE FROM reservations
                WHERE id = ?
            """, (reservation_id,))

            conn.commit()

        except sqlite3.Error:
            conn.rollback()
            logger.exception("reservation_delete_failed")
            flash("Reservasi gagal dihapus.", "error")
            return redirect(url_for("home"))
        finally:
            conn.close()

        logger.info(
            "reservation_deleted id=%s by=%s",
            reservation_id,
            session.get("username"),
        )
        flash("Reservasi berhasil dihapus.", "success")
        return redirect(url_for("home"))

    # ---------------------------------------------------------
    # Orders
    # ADMIN and USER can create orders.
    # USER can only read their own orders.
    # ADMIN can manage all orders.
    # ---------------------------------------------------------

    @app.post("/orders")
    @roles_required("ADMIN", "USER")
    def create_order():
        data = request.get_json(silent=True) or request.form

        try:
            customer_name = str(data["customer_name"]).strip()
            food_name = str(data["food_name"]).strip()
            quantity = int(data["quantity"])
            price = int(data["price"])

            if (
                not customer_name or len(customer_name) > 100
                or not food_name or len(food_name) > 100
                or not 1 <= quantity <= 1000
                or not 0 <= price <= 100_000_000
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return jsonify({"message": "Invalid order data"}), 400

        total = quantity * price
        conn = db()

        try:
            cursor = conn.execute("""
                INSERT INTO orders (
                    customer_name,
                    food_name,
                    quantity,
                    price,
                    total,
                    user_id
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                customer_name,
                food_name,
                quantity,
                price,
                total,
                session["user_id"],
            ))

            order_id = cursor.lastrowid

            conn.execute("""
                INSERT INTO usage_records (order_id, quantity)
                VALUES (?, ?)
            """, (order_id, quantity))

            conn.commit()

        except sqlite3.Error:
            conn.rollback()
            logger.exception("order_creation_failed")
            return jsonify({
                "message": "Unable to create order"
            }), 500
        finally:
            conn.close()

        logger.info(
            "order_created order_id=%s by=%s",
            order_id,
            session.get("username"),
        )

        if request.is_json:
            return jsonify({
                "message": "Order created successfully",
                "order_id": order_id,
                "total": total,
            }), 201

        flash("Pesanan berhasil ditambahkan.", "success")
        return redirect(url_for("home"))

    @app.get("/orders")
    @roles_required("ADMIN", "USER")
    def get_orders():
        conn = db()

        try:
            if session.get("role") == "ADMIN":
                rows = conn.execute("""
                    SELECT *
                    FROM orders
                    ORDER BY id DESC
                """).fetchall()
            else:
                rows = conn.execute("""
                    SELECT *
                    FROM orders
                    WHERE user_id = ?
                    ORDER BY id DESC
                """, (session["user_id"],)).fetchall()

            result = [dict(row) for row in rows]

        finally:
            conn.close()

        return jsonify(result), 200

    @app.route("/orders/<int:order_id>", methods=["PUT", "POST"])
    @roles_required("ADMIN")
    def update_order(order_id):
        data = request.get_json(silent=True) or request.form

        try:
            customer_name = str(data["customer_name"]).strip()
            food_name = str(data["food_name"]).strip()
            quantity = int(data["quantity"])
            price = int(data["price"])

            if (
                not customer_name or len(customer_name) > 100
                or not food_name or len(food_name) > 100
                or not 1 <= quantity <= 1000
                or not 0 <= price <= 100_000_000
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return jsonify({"message": "Invalid order data"}), 400

        total = quantity * price
        conn = db()

        try:
            cursor = conn.execute("""
                UPDATE orders
                SET customer_name = ?,
                    food_name = ?,
                    quantity = ?,
                    price = ?,
                    total = ?
                WHERE id = ?
            """, (
                customer_name,
                food_name,
                quantity,
                price,
                total,
                order_id,
            ))
            conn.commit()
            changed = cursor.rowcount

        except sqlite3.Error:
            conn.rollback()
            logger.exception("order_update_failed")
            return jsonify({"message": "Unable to update order"}), 500
        finally:
            conn.close()

        if not changed:
            return jsonify({"message": "Order not found"}), 404

        if request.is_json:
            return jsonify({
                "message": "Order updated successfully",
                "order_id": order_id,
                "total": total,
            }), 200

        flash("Pesanan berhasil diperbarui.", "success")
        return redirect(url_for("home"))

    @app.post("/orders/<int:order_id>/delete")
    @roles_required("ADMIN")
    def delete_order_form(order_id):
        conn = db()

        try:
            conn.execute("BEGIN IMMEDIATE")

            conn.execute("""
                DELETE FROM usage_records
                WHERE order_id = ?
            """, (order_id,))

            cursor = conn.execute("""
                DELETE FROM orders
                WHERE id = ?
            """, (order_id,))

            conn.commit()
            deleted = cursor.rowcount

        except sqlite3.Error:
            conn.rollback()
            logger.exception("order_delete_failed")
            flash("Pesanan gagal dihapus.", "error")
            return redirect(url_for("home"))
        finally:
            conn.close()

        if not deleted:
            flash("Order tidak ditemukan.", "error")
        else:
            logger.info(
                "order_deleted order_id=%s by=%s",
                order_id,
                session.get("username"),
            )
            flash("Pesanan berhasil dihapus.", "success")

        return redirect(url_for("home"))

    @app.delete("/orders/<int:order_id>")
    @roles_required("ADMIN")
    def delete_order(order_id):
        conn = db()

        try:
            conn.execute("BEGIN IMMEDIATE")

            conn.execute("""
                DELETE FROM usage_records
                WHERE order_id = ?
            """, (order_id,))

            cursor = conn.execute("""
                DELETE FROM orders
                WHERE id = ?
            """, (order_id,))

            conn.commit()
            deleted = cursor.rowcount

        except sqlite3.Error:
            conn.rollback()
            logger.exception("order_delete_failed")
            return jsonify({"message": "Unable to delete order"}), 500
        finally:
            conn.close()

        if not deleted:
            return jsonify({"message": "Order not found"}), 404

        logger.info(
            "order_deleted order_id=%s by=%s",
            order_id,
            session.get("username"),
        )

        return jsonify({
            "message": "Order deleted successfully",
            "order_id": order_id,
        }), 200

    # ---------------------------------------------------------
    # Table usage and metering
    # ---------------------------------------------------------

    @app.post("/table-usage")
    @roles_required("ADMIN")
    def add_table_usage():
        data = request.get_json(silent=True) or request.form

        try:
            hours = int(data["hours"])
        except (KeyError, TypeError, ValueError):
            return jsonify({
                "message": "Hours must be a positive integer"
            }), 400

        if not 1 <= hours <= 720:
            return jsonify({
                "message": "Hours must be between 1 and 720"
            }), 400

        conn = db()

        try:
            conn.execute(
                "INSERT INTO table_usage (hours) VALUES (?)",
                (hours,),
            )
            conn.commit()

        except sqlite3.Error:
            conn.rollback()
            logger.exception("table_usage_creation_failed")
            return jsonify({
                "message": "Unable to record table usage"
            }), 500
        finally:
            conn.close()

        if request.is_json:
            return jsonify({
                "message": "Table usage recorded successfully",
                "hours": hours,
            }), 201

        flash("Penggunaan meja berhasil dicatat.", "success")
        return redirect(url_for("home"))

    @app.get("/usage")
    @roles_required("ADMIN")
    def get_usage():
        conn = db()

        try:
            result = {
                "transaction_count": conn.execute("""
                    SELECT COUNT(*)
                    FROM usage_records
                """).fetchone()[0],

                "total_portions": conn.execute("""
                    SELECT COALESCE(SUM(quantity), 0)
                    FROM usage_records
                """).fetchone()[0],

                "total_table_hours": conn.execute("""
                    SELECT COALESCE(SUM(hours), 0)
                    FROM table_usage
                """).fetchone()[0],
            }

        finally:
            conn.close()

        return jsonify(result), 200

    # ---------------------------------------------------------
    # ADMIN billing
    # ---------------------------------------------------------

    @app.get("/billing")
    @roles_required("ADMIN")
    def get_billing():
        conn = db()

        try:
            transaction_count = conn.execute("""
                SELECT COUNT(*)
                FROM usage_records
            """).fetchone()[0]

            total_portions = conn.execute("""
                SELECT COALESCE(SUM(quantity), 0)
                FROM usage_records
            """).fetchone()[0]

            total_table_hours = conn.execute("""
                SELECT COALESCE(SUM(hours), 0)
                FROM table_usage
            """).fetchone()[0]

        finally:
            conn.close()

        transaction_cost = transaction_count * 1000
        portion_cost = total_portions * 500
        table_cost = total_table_hours * 2000

        return jsonify({
            "usage": {
                "transaction_count": transaction_count,
                "total_portions": total_portions,
                "total_table_hours": total_table_hours,
            },
            "rates": {
                "per_transaction": 1000,
                "per_portion": 500,
                "per_table_hour": 2000,
            },
            "costs": {
                "transaction_cost": transaction_cost,
                "portion_cost": portion_cost,
                "table_cost": table_cost,
            },
            "total_cost": (
                transaction_cost + portion_cost + table_cost
            ),
            "currency": "IDR",
        }), 200

    # ---------------------------------------------------------
    # Error handlers
    # ---------------------------------------------------------

    @app.errorhandler(403)
    def forbidden(_error):
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"message": "Access denied"}), 403

        return render_template(
            "error.html",
            code=403,
            message="Akses ditolak. Anda tidak memiliki izin.",
        ), 403

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"message": "Not found"}), 404

        return render_template(
            "error.html",
            code=404,
            message="Halaman tidak ditemukan.",
        ), 404

    return app


def _bootstrap_user(database, username, password, role):
    if not username and not password:
        return

    if (
        not username
        or not password
        or len(password) < 12
    ):
        raise RuntimeError(
            f"{role} username/password must be set "
            "and password must contain at least 12 characters"
        )

    conn = get_connection(database)

    try:
        conn.execute("""
            INSERT INTO users (username, password_hash, role)
            VALUES (?, ?, ?)
            ON CONFLICT(username) DO NOTHING
        """, (
            username,
            generate_password_hash(password),
            role,
        ))
        conn.commit()

    except sqlite3.Error:
        conn.rollback()
        raise

    finally:
        conn.close()


app = create_app()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=False,
    )
