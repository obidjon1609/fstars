from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from database.db import DatabaseManager


class UserRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_or_create(
        self,
        user_id: int,
        username: str | None,
        full_name: str,
        referrer_id: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            if row is not None:
                await conn.execute(
                    "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                    (username, full_name, user_id),
                )
                await conn.commit()
                updated = await self.get_by_id(user_id)
                return updated or dict(row), False

            valid_referrer: int | None = None
            if referrer_id and referrer_id != user_id:
                ref_cursor = await conn.execute(
                    "SELECT user_id FROM users WHERE user_id = ?", (referrer_id,)
                )
                if await ref_cursor.fetchone() is not None:
                    valid_referrer = referrer_id

            ins_cursor = await conn.execute(
                "INSERT OR IGNORE INTO users (user_id, username, full_name, referrer_id) VALUES (?, ?, ?, ?)",
                (user_id, username, full_name, valid_referrer),
            )
            created_now = ins_cursor.rowcount > 0
            if created_now and valid_referrer is not None:
                await conn.execute(
                    "UPDATE users SET referrals_count = referrals_count + 1 WHERE user_id = ?",
                    (valid_referrer,),
                )
            await conn.commit()
            created = await self.get_by_id(user_id)
            return created or {}, created_now

    async def claim_register_bonus(self, user_id: int) -> int | None:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                """
                UPDATE users
                SET register_bonus_paid = 1
                WHERE user_id = ? AND COALESCE(register_bonus_paid, 0) = 0 AND referrer_id IS NOT NULL
                """,
                (user_id,),
            )
            if cursor.rowcount == 0:
                return None
            row_cursor = await conn.execute(
                "SELECT referrer_id FROM users WHERE user_id = ?", (user_id,)
            )
            row = await row_cursor.fetchone()
            await conn.commit()
            return int(row["referrer_id"]) if row and row["referrer_id"] else None

    async def get_by_id(self, user_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def set_tc_account_link(self, user_id: int, link: str | None) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE users SET tc_account_link = ? WHERE user_id = ?",
            (link, user_id),
        )
        await conn.commit()

    async def get_tc_account_link(self, user_id: int) -> str | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT tc_account_link FROM users WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        value = str(row["tc_account_link"] or "").strip()
        return value or None

    async def credit_balance(self, user_id: int, amount: float) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?",
            (amount, user_id),
        )
        await conn.commit()

    async def deduct_balance_atomic(self, user_id: int, amount: float) -> bool:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE users SET balance = balance - ?, total_spent = total_spent + ? WHERE user_id = ? AND balance >= ?",
                (amount, amount, user_id, amount),
            )
            if cursor.rowcount == 0:
                return False
            await conn.commit()
            return True

    async def pay_order_from_balance(
        self, order_uid: str, user_id: int, amount: int
    ) -> bool:
        async with self.db.transaction() as conn:
            balance_cursor = await conn.execute(
                """
                UPDATE users
                SET balance = balance - ?, total_spent = total_spent + ?
                WHERE user_id = ? AND balance >= ?
                """,
                (amount, amount, user_id, amount),
            )
            if balance_cursor.rowcount == 0:
                return False

            order_cursor = await conn.execute(
                """
                UPDATE orders SET status = 'processing', payment_method = 'balance'
                WHERE order_uid = ? AND user_id = ? AND status = 'pending'
                    AND receipt_file_id IS NULL
                    AND order_type != 'topup' AND amount_uzs = ?
                """,
                (order_uid, user_id, amount),
            )
            if order_cursor.rowcount == 0:
                return False
            await conn.commit()
            return True

    async def add_total_spent(self, user_id: int, amount: float) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE users SET total_spent = MAX(0, total_spent + ?) WHERE user_id = ?",
            (amount, user_id),
        )
        await conn.commit()

    async def get_top_spenders(self, limit: int = 10) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT user_id, username, full_name, total_spent FROM users ORDER BY total_spent DESC LIMIT ?",
            (limit,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_all_user_ids(self) -> list[int]:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT user_id FROM users")
        rows = await cursor.fetchall()
        return [int(r["user_id"]) for r in rows]

    async def count_users(self) -> int:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT COUNT(*) AS cnt FROM users")
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def search(self, query: str = "", limit: int = 30) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        query = query.strip()
        if query:
            like = f"%{query}%"
            cursor = await conn.execute(
                """
                SELECT * FROM users
                WHERE CAST(user_id AS TEXT) LIKE ? OR username LIKE ? OR full_name LIKE ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (like, like, like, limit),
            )
        else:
            cursor = await conn.execute(
                "SELECT * FROM users ORDER BY created_at DESC LIMIT ?", (limit,)
            )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


class ProductRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_by_category(
        self, category: str, active_only: bool = True
    ) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        if active_only:
            cursor = await conn.execute(
                "SELECT * FROM products WHERE category = ? AND is_active = 1 ORDER BY price_uzs ASC, id ASC",
                (category,),
            )
        else:
            cursor = await conn.execute(
                "SELECT * FROM products WHERE category = ? ORDER BY price_uzs ASC, id ASC",
                (category,),
            )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_active_catalog(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM products WHERE is_active = 1 ORDER BY category ASC, price_uzs ASC, id ASC"
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_all(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM products ORDER BY category ASC, price_uzs ASC, id ASC"
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_by_id(self, product_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT * FROM products WHERE id = ?", (product_id,))
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def create_product(
        self, category: str, title: str, price_uzs: int, api_code: str | None = None
    ) -> int:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "INSERT INTO products (category, api_code, title, price_uzs, is_active) VALUES (?, ?, ?, ?, 1)",
            (category, api_code, title, price_uzs),
        )
        await conn.commit()
        return int(cursor.lastrowid)

    async def update_price(self, product_id: int, price_uzs: int) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE products SET price_uzs = ? WHERE id = ?",
            (price_uzs, product_id),
        )
        await conn.commit()

    async def toggle_active(self, product_id: int) -> int:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE products SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
            (product_id,),
        )
        await conn.commit()
        row = await self.get_by_id(product_id)
        return int(row["is_active"]) if row else 0

    async def delete_product(self, product_id: int) -> None:
        conn = self.db.get_connection()
        await conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        await conn.commit()


class OrderRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create_order(
        self,
        order_uid: str,
        user_id: int,
        order_type: str,
        target: str,
        quantity: int,
        amount_uzs: int,
        payment_method: str,
        status: str,
        receipt_file_id: str | None = None,
        receipt_unique_id: str | None = None,
        item_title: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        conn = self.db.get_connection()
        await conn.execute(
            """
            INSERT INTO orders (
                order_uid, user_id, order_type, target, quantity,
                amount_uzs, payment_method, receipt_file_id, receipt_unique_id, status, item_title, params_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_uid,
                user_id,
                order_type,
                target,
                quantity,
                amount_uzs,
                payment_method,
                receipt_file_id,
                receipt_unique_id,
                status,
                item_title,
                json.dumps(params, ensure_ascii=False) if params else None,
            ),
        )
        await conn.commit()
        created = await self.get_by_uid(order_uid)
        return created or {}

    async def get_by_uid(self, order_uid: str) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM orders WHERE order_uid = ?", (order_uid,)
        )
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def get_latest_pending_order(self, user_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT * FROM orders
            WHERE user_id = ? AND status = 'pending' AND receipt_file_id IS NULL
            ORDER BY rowid DESC LIMIT 1
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def receipt_exists(self, receipt_unique_id: str) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT 1 FROM orders WHERE receipt_unique_id = ? LIMIT 1",
            (receipt_unique_id,),
        )
        row = await cursor.fetchone()
        return row is not None

    async def set_receipt(
        self, order_uid: str, receipt_file_id: str, receipt_unique_id: str
    ) -> bool:
        conn = self.db.get_connection()
        try:
            cursor = await conn.execute(
                """
                UPDATE orders SET receipt_file_id = ?, receipt_unique_id = ?
                WHERE order_uid = ? AND status = 'pending' AND receipt_file_id IS NULL
                """,
                (receipt_file_id, receipt_unique_id, order_uid),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except sqlite3.IntegrityError:
            await conn.rollback()
            return False

    async def mark_paid_external(
        self, order_uid: str, payment_method: str, payment_tx: str, new_status: str = "processing"
    ) -> bool:
        conn = self.db.get_connection()
        try:
            cursor = await conn.execute(
                """
                UPDATE orders
                SET status = ?, payment_method = ?, payment_tx = ?
                WHERE order_uid = ? AND status = 'pending' AND payment_tx IS NULL
                """,
                (new_status, payment_method, payment_tx, order_uid),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except sqlite3.IntegrityError:
            await conn.rollback()
            return False

    async def cancel_pending_order(self, order_uid: str, user_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE orders SET status = 'cancelled'
            WHERE order_uid = ? AND user_id = ? AND status = 'pending' AND receipt_file_id IS NULL
            """,
            (order_uid, user_id),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def set_admin_messages(
        self, order_uid: str, admin_messages: dict[str, int]
    ) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE orders SET admin_messages_json = ? WHERE order_uid = ?",
            (json.dumps(admin_messages), order_uid),
        )
        await conn.commit()

    async def claim_pending_order(self, order_uid: str, admin_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "UPDATE orders SET status = 'processing', processed_by = ? WHERE order_uid = ? AND status = 'pending'",
            (admin_id, order_uid),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def complete_processing_order(
        self, order_uid: str, admin_id: int
    ) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE orders SET status = 'completed', processed_by = ?
            WHERE order_uid = ? AND status = 'processing'
              AND NOT EXISTS (SELECT 1 FROM flow_payments WHERE uid=orders.order_uid)
              AND NOT EXISTS (SELECT 1 FROM bot_provider_pending WHERE uid=orders.order_uid)
            """,
            (admin_id, order_uid),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def update_status(
        self,
        order_uid: str,
        status: str,
        processed_by: int | None = None,
        external_order_id: str | None = None,
    ) -> None:
        conn = self.db.get_connection()
        if processed_by is not None and external_order_id is not None:
            await conn.execute(
                "UPDATE orders SET status = ?, processed_by = ?, external_order_id = ? WHERE order_uid = ?",
                (status, processed_by, external_order_id, order_uid),
            )
        elif processed_by is not None:
            await conn.execute(
                "UPDATE orders SET status = ?, processed_by = ? WHERE order_uid = ?",
                (status, processed_by, order_uid),
            )
        elif external_order_id is not None:
            await conn.execute(
                "UPDATE orders SET status = ?, external_order_id = ? WHERE order_uid = ?",
                (status, external_order_id, order_uid),
            )
        else:
            await conn.execute(
                "UPDATE orders SET status = ? WHERE order_uid = ?",
                (status, order_uid),
            )
        await conn.commit()

    async def get_user_orders(
        self, user_id: int, limit: int = 15
    ) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY rowid DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_admin_orders(
        self, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        if status:
            cursor = await conn.execute(
                """
                SELECT o.*, u.username, u.full_name
                FROM orders o LEFT JOIN users u ON u.user_id = o.user_id
                WHERE o.status = ? ORDER BY o.rowid DESC LIMIT ?
                """,
                (status, limit),
            )
        else:
            cursor = await conn.execute(
                """
                SELECT o.*, u.username, u.full_name
                FROM orders o LEFT JOIN users u ON u.user_id = o.user_id
                ORDER BY o.rowid DESC LIMIT ?
                """,
                (limit,),
            )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_status_counts(self) -> dict[str, int]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT status, COUNT(*) AS count FROM orders GROUP BY status"
        )
        rows = await cursor.fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    async def count_user_pending_orders(self, user_id: int) -> int:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT COUNT(*) AS cnt FROM orders WHERE user_id = ? AND status IN ('pending', 'processing', 'review')",
            (user_id,),
        )
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def get_processing_post_stars_orders(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT * FROM orders
            WHERE order_type = 'post_stars' AND status = 'processing'
                AND external_order_id IS NOT NULL AND external_order_id != ''
            """
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_stats(self) -> dict[str, Any]:
        conn = self.db.get_connection()
        total_cursor = await conn.execute(
            "SELECT COUNT(*) AS total_orders, COALESCE(SUM(CASE WHEN status IN ('completed', 'processing', 'partial') THEN amount_uzs ELSE 0 END), 0) AS total_revenue FROM orders"
        )
        total_row = await total_cursor.fetchone()
        today_cursor = await conn.execute(
            "SELECT COUNT(*) AS today_orders, COALESCE(SUM(CASE WHEN status IN ('completed', 'processing', 'partial') THEN amount_uzs ELSE 0 END), 0) AS today_revenue FROM orders WHERE DATE(created_at, 'localtime') = DATE('now', 'localtime')"
        )
        today_row = await today_cursor.fetchone()
        return {
            "total_orders": int(total_row["total_orders"]) if total_row else 0,
            "total_revenue": int(total_row["total_revenue"]) if total_row else 0,
            "today_orders": int(today_row["today_orders"]) if today_row else 0,
            "today_revenue": int(today_row["today_revenue"]) if today_row else 0,
        }


class TextRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_all(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT * FROM bot_texts ORDER BY category ASC, key ASC")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def update_text(
        self, key: str, value: str, custom_emoji_id: str | None = None
    ) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE bot_texts SET value = ?, custom_emoji_id = ? WHERE key = ?",
            (value, custom_emoji_id, key),
        )
        await conn.commit()


class SettingsRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_all(self) -> dict[str, str]:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT key, value FROM system_settings")
        rows = await cursor.fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    async def set_value(self, key: str, value: str) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "INSERT INTO system_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await conn.commit()


class AuditRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def log(self, admin_id: int, action: str, details: str) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "INSERT INTO audit_logs (admin_id, action, details) VALUES (?, ?, ?)",
            (admin_id, action, details),
        )
        await conn.commit()


class ContestRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create(
        self,
        admin_id: int,
        channel: str,
        text: str,
        prize: str | None = None,
    ) -> int:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "INSERT INTO contests (admin_id, channel, text, prize) VALUES (?, ?, ?, ?)",
            (admin_id, channel, text, prize),
        )
        await conn.commit()
        return int(cursor.lastrowid)

    async def set_message_id(self, contest_id: int, message_id: int) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE contests SET message_id = ? WHERE id = ?",
            (message_id, contest_id),
        )
        await conn.commit()

    async def get(self, contest_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM contests WHERE id = ?", (contest_id,)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def list_active(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT c.*, (SELECT COUNT(*) FROM contest_participants p WHERE p.contest_id = c.id) AS participants_count
            FROM contests c
            WHERE c.status = 'active'
            ORDER BY c.id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT c.*, (SELECT COUNT(*) FROM contest_participants p WHERE p.contest_id = c.id) AS participants_count
            FROM contests c
            ORDER BY c.id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def add_participant(
        self, contest_id: int, user_id: int, username: str | None
    ) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "INSERT OR IGNORE INTO contest_participants (contest_id, user_id, username) VALUES (?, ?, ?)",
            (contest_id, user_id, username),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def get_participants(self, contest_id: int) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM contest_participants WHERE contest_id = ? ORDER BY joined_at ASC",
            (contest_id,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def finish(
        self, contest_id: int, winner_id: int | None
    ) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE contests SET status = 'finished', winner_id = ? WHERE id = ?",
            (winner_id, contest_id),
        )
        await conn.commit()


class SupportTicketRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create(self, user_id: int, body: str) -> int:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO support_tickets (user_id) VALUES (?)", (user_id,)
            )
            ticket_id = int(cursor.lastrowid)
            await conn.execute(
                "INSERT INTO support_ticket_messages (ticket_id, sender_id, body) VALUES (?, ?, ?)",
                (ticket_id, user_id, body),
            )
            await conn.commit()
            return ticket_id

    async def add_message(
        self, ticket_id: int, sender_id: int, body: str
    ) -> bool:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO support_ticket_messages (ticket_id, sender_id, body)
                SELECT id, ?, ? FROM support_tickets
                WHERE id = ? AND status = 'open'
                """,
                (sender_id, body, ticket_id),
            )
            if cursor.rowcount == 0:
                return False
            await conn.execute(
                "UPDATE support_tickets SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (ticket_id,),
            )
            await conn.commit()
            return True

    async def get(self, ticket_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT t.*, u.username, u.full_name
            FROM support_tickets t LEFT JOIN users u ON u.user_id = t.user_id
            WHERE t.id = ?
            """,
            (ticket_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def list_messages(self, ticket_id: int) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM support_ticket_messages WHERE ticket_id = ? ORDER BY id",
            (ticket_id,),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def close(self, ticket_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE support_tickets
            SET status = 'closed', updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'open'
            """,
            (ticket_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0


class PromotionRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create(
        self,
        code: str,
        credit_amount: int,
        max_uses: int,
        expires_at: str | None,
        created_by: int,
    ) -> bool:
        conn = self.db.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO promo_codes
                    (code, credit_amount, max_uses, expires_at, created_by)
                VALUES (?, ?, ?, ?, ?)
                """,
                (code, credit_amount, max_uses, expires_at, created_by),
            )
            await conn.commit()
            return True
        except sqlite3.IntegrityError:
            await conn.rollback()
            return False

    async def redeem(self, code: str, user_id: int) -> tuple[str, int]:
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT * FROM promo_codes WHERE code = ?", (code,)
            )
            promo = await cursor.fetchone()
            if not promo or not promo["is_active"]:
                return "unavailable", 0
            if promo["expires_at"] and str(promo["expires_at"]) <= datetime.now().strftime(
                "%Y-%m-%d %H:%M:%S"
            ):
                return "expired", 0
            redeemed = await conn.execute(
                "SELECT 1 FROM promo_redemptions WHERE code = ? AND user_id = ?",
                (code, user_id),
            )
            if await redeemed.fetchone():
                return "already_used", 0
            if int(promo["used_count"]) >= int(promo["max_uses"]):
                return "exhausted", 0

            await conn.execute(
                "INSERT INTO promo_redemptions (code, user_id) VALUES (?, ?)",
                (code, user_id),
            )
            await conn.execute(
                "UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?",
                (code,),
            )
            balance_cursor = await conn.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (int(promo["credit_amount"]), user_id),
            )
            if balance_cursor.rowcount == 0:
                return "user_missing", 0
            await conn.commit()
            return "redeemed", int(promo["credit_amount"])

    async def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM promo_codes ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def set_active(self, code: str, active: bool) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "UPDATE promo_codes SET is_active = ? WHERE code = ?",
            (int(active), code),
        )
        await conn.commit()
        return cursor.rowcount > 0


class AdminRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get(self, user_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM admins WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def list_all(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT a.user_id, a.role, a.added_by, a.created_at,
                   u.username, u.full_name
            FROM admins a
            LEFT JOIN users u ON u.user_id = a.user_id
            ORDER BY a.created_at ASC
            """
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def upsert(
        self, user_id: int, role: str, added_by: int | None = None
    ) -> None:
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO admins (user_id, role, added_by)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    role = excluded.role,
                    added_by = excluded.added_by
                """,
                (user_id, role, added_by),
            )
            await conn.commit()

    async def set_role(self, user_id: int, role: str) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "UPDATE admins SET role = ? WHERE user_id = ?", (role, user_id)
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def delete(self, user_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "DELETE FROM admins WHERE user_id = ?", (user_id,)
        )
        await conn.commit()
        return cursor.rowcount > 0
