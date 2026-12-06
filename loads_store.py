import sqlite3
from contextlib import contextmanager
from datetime import datetime


class LoadsStore:
    """Хранит: какой load number привязан к какой Telegram-группе, и журнал звонков."""

    def __init__(self, path):
        self.path = str(path)

        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS loads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    load_number TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    group_name TEXT,
                    pickup_city TEXT,
                    pickup_state TEXT,
                    delivery_city TEXT,
                    delivery_state TEXT,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    UNIQUE (load_number, chat_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    load_number TEXT,
                    mc_number TEXT,
                    caller_number TEXT,
                    delivered_groups INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def register(self, load_number, chat_id, group_name, route=None):
        """Привязывает load к группе. Возвращает 'created' или 'updated'."""
        route = route or {}
        values = (
            route.get("pickup_city", "").lower() or None,
            route.get("pickup_state", "").upper() or None,
            route.get("delivery_city", "").lower() or None,
            route.get("delivery_state", "").upper() or None,
        )

        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM loads WHERE load_number=? AND chat_id=?",
                (load_number, chat_id),
            ).fetchone()

            if existing:
                conn.execute(
                    """
                    UPDATE loads
                    SET group_name=?, pickup_city=?, pickup_state=?,
                        delivery_city=?, delivery_state=?, active=1
                    WHERE id=?
                    """,
                    (group_name, *values, existing["id"]),
                )
                return "updated"

            conn.execute(
                """
                INSERT INTO loads (
                    load_number, chat_id, group_name,
                    pickup_city, pickup_state, delivery_city, delivery_state,
                    active, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (load_number, chat_id, group_name, *values, datetime.now().isoformat()),
            )
            return "created"

    def unregister(self, load_number, chat_id):
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE loads SET active=0 WHERE load_number=? AND chat_id=? AND active=1",
                (load_number, chat_id),
            )
            return cursor.rowcount > 0

    def groups_for_load(self, load_number):
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM loads WHERE load_number=? AND active=1",
                (load_number,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_for_chat(self, chat_id, limit=50):
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM loads WHERE chat_id=? AND active=1 ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def log_call(self, load_number, mc_number, caller_number, delivered_groups):
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO calls (
                    load_number, mc_number, caller_number, delivered_groups, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (load_number, mc_number, caller_number, delivered_groups,
                 datetime.now().isoformat()),
            )
