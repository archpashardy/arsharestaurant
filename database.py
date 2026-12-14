
import os
import sqlite3
from pathlib import Path


DEFAULT_MENU = [
    ("Nasi Goreng Spesial", 25000, "Main Course"),
    ("Ayam Bakar", 30000, "Main Course"),
    ("Mie Goreng", 20000, "Main Course"),
    ("French Fries", 15000, "Snack"),
    ("Es Lemon Tea", 10000, "Drink"),
]


def get_connection(database=None):
    path = database or os.environ.get(
        "DB_PATH",
        "restaurant.db"
    )

    Path(path).parent.mkdir(
        parents=True,
        exist_ok=True
    )

    conn = sqlite3.connect(
        path,
        timeout=10
    )

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")

    return conn


def create_table(database=None):
    conn = get_connection(database)

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_name TEXT NOT NULL,
                food_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                price INTEGER NOT NULL,
                total INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                quantity INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS table_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hours INTEGER NOT NULL
            )
        """)

        conn.commit()

    except sqlite3.Error:
        conn.rollback()
        raise

    finally:
        conn.close()


def init_security_tables(database=None):
    conn = get_connection(database)

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
                    CHECK(role IN ('ADMIN', 'USER')),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                reservation_date TEXT NOT NULL,
                reservation_time TEXT NOT NULL,
                guest_count INTEGER NOT NULL,
                table_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK(status IN (
                        'PENDING',
                        'APPROVED',
                        'REJECTED'
                    )),
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id)
                    REFERENCES users(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS menu_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                price INTEGER NOT NULL CHECK(price >= 0),
                category TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS preorders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reservation_id INTEGER NOT NULL UNIQUE,
                ordering_mode TEXT NOT NULL
                    CHECK(ordering_mode IN (
                        'PREORDER',
                        'AT_RESTAURANT'
                    )),
                total INTEGER NOT NULL DEFAULT 0
                    CHECK(total >= 0),
                status TEXT NOT NULL DEFAULT 'PENDING',
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(reservation_id)
                    REFERENCES reservations(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS preorder_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preorder_id INTEGER NOT NULL,
                menu_item_id INTEGER,
                food_name TEXT NOT NULL,
                item_option TEXT NOT NULL DEFAULT '',
                quantity INTEGER NOT NULL
                    CHECK(quantity > 0),
                unit_price INTEGER NOT NULL
                    CHECK(unit_price >= 0),
                subtotal INTEGER NOT NULL
                    CHECK(subtotal >= 0),
                FOREIGN KEY(preorder_id)
                    REFERENCES preorders(id)
                    ON DELETE CASCADE,
                FOREIGN KEY(menu_item_id)
                    REFERENCES menu_items(id)
                    ON DELETE SET NULL
            )
        """)

        # Add ownership to orders without deleting existing records.
        # Existing orders remain with user_id = NULL.
        order_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(orders)"
            ).fetchall()
        }

        if "user_id" not in order_columns:
            conn.execute("""
                ALTER TABLE orders
                ADD COLUMN user_id INTEGER
                    REFERENCES users(id)
            """)

        conn.executemany("""
            INSERT OR IGNORE INTO menu_items (
                name,
                price,
                category
            )
            VALUES (?, ?, ?)
        """, DEFAULT_MENU)

        preorder_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(preorder_items)"
            ).fetchall()
        }

        if "item_option" not in preorder_columns:
            conn.execute("""
                ALTER TABLE preorder_items
                ADD COLUMN item_option TEXT NOT NULL DEFAULT ''
            """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_reservations_slot
            ON reservations (
                reservation_date,
                reservation_time,
                table_number,
                status
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_reservations_user
            ON reservations(user_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_preorder_items_preorder
            ON preorder_items(preorder_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_orders_user
            ON orders(user_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_usage_records_order
            ON usage_records(order_id)
        """)

        # Repair old preorder statuses using reservation status.
        # Existing records are preserved.
        conn.execute("""
            UPDATE preorders
            SET status = (
                SELECT reservations.status
                FROM reservations
                WHERE reservations.id = preorders.reservation_id
            )
            WHERE EXISTS (
                SELECT 1
                FROM reservations
                WHERE reservations.id = preorders.reservation_id
            )
        """)

        conn.commit()

    except sqlite3.Error:
        conn.rollback()
        raise

    finally:
        conn.close()
