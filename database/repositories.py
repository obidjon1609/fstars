import json
import sqlite3
from typing import Any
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
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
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
        except Exception:
            await conn.rollback()
            raise

    async def claim_register_bonus(self, user_id: int) -> int | None:
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = await conn.execute(
                """
                UPDATE users
                SET register_bonus_paid = 1
                WHERE user_id = ? AND COALESCE(register_bonus_paid, 0) = 0 AND referrer_id IS NOT NULL
                """,
                (user_id,),
            )
            if cursor.rowcount == 0:
                await conn.rollback()
                return None
            row_cursor = await conn.execute(
                "SELECT referrer_id FROM users WHERE user_id = ?", (user_id,)
            )
            row = await row_cursor.fetchone()
            await conn.commit()
            return int(row["referrer_id"]) if row and row["referrer_id"] else None
        except Exception:
            await conn.rollback()
            raise

    async def get_by_id(self, user_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def credit_balance(self, user_id: int, amount: float) -> None:
        conn = self.db.get_connection()
        await conn.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?",
            (amount, user_id),
        )
        await conn.commit()

    async def deduct_balance_atomic(self, user_id: int, amount: float) -> bool:
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = await conn.execute(
                "UPDATE users SET balance = balance - ?, total_spent = total_spent + ? WHERE user_id = ? AND balance >= ?",
                (amount, amount, user_id, amount),
            )
            if cursor.rowcount == 0:
                await conn.rollback()
                return False
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

    async def pay_order_from_balance(
        self, order_uid: str, user_id: int, amount: int
    ) -> bool:
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            balance_cursor = await conn.execute(
                """
                UPDATE users
                SET balance = balance - ?, total_spent = total_spent + ?
                WHERE user_id = ? AND balance >= ?
                """,
                (amount, amount, user_id, amount),
            )
            if balance_cursor.rowcount == 0:
                await conn.rollback()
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
                await conn.rollback()
                return False
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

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
    ) -> dict[str, Any]:
        conn = self.db.get_connection()
        await conn.execute(
            """
            INSERT INTO orders (
                order_uid, user_id, order_type, target, quantity,
                amount_uzs, payment_method, receipt_file_id, receipt_unique_id, status, item_title
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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


class NftRentRepository:
    PENDING_STATUSES = (
        "awaiting_payment",
        "awaiting_review",
        "awaiting_account_link",
        "install_pending",
        "removal_pending",
    )

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_nfts(self, active_only: bool = True) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        if active_only:
            statuses = (*self.PENDING_STATUSES, "active")
            placeholders = ",".join("?" for _ in statuses)
            cursor = await conn.execute(
                f"""
                SELECT n.* FROM rental_nfts AS n
                WHERE n.is_active = 1
                    AND NOT EXISTS (
                        SELECT 1 FROM nft_rentals AS r
                        WHERE r.nft_id = n.id AND r.status IN ({placeholders})
                    )
                ORDER BY n.id DESC
                """,
                statuses,
            )
        else:
            cursor = await conn.execute(
                "SELECT * FROM rental_nfts ORDER BY id DESC"
            )
        return [dict(row) for row in await cursor.fetchall()]

    async def get_reserved_nft_ids(self) -> set[int]:
        conn = self.db.get_connection()
        statuses = (*self.PENDING_STATUSES, "active")
        placeholders = ",".join("?" for _ in statuses)
        cursor = await conn.execute(
            f"SELECT DISTINCT nft_id FROM nft_rentals WHERE status IN ({placeholders})",
            statuses,
        )
        return {int(row["nft_id"]) for row in await cursor.fetchall()}

    async def get_nft(self, nft_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM rental_nfts WHERE id = ?", (nft_id,)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def create_nft(
        self, title: str, nft_address: str, daily_price_nano: int
    ) -> int:
        conn = self.db.get_connection()
        try:
            cursor = await conn.execute(
                """
                INSERT INTO rental_nfts (title, nft_address, daily_price_nano)
                VALUES (?, ?, ?)
                """,
                (title, nft_address, daily_price_nano),
            )
            await conn.commit()
            return int(cursor.lastrowid)
        except sqlite3.IntegrityError:
            await conn.rollback()
            raise

    async def toggle_nft(self, nft_id: int) -> int | None:
        conn = self.db.get_connection()
        await conn.execute(
            """
            UPDATE rental_nfts
            SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END
            WHERE id = ?
            """,
            (nft_id,),
        )
        await conn.commit()
        nft = await self.get_nft(nft_id)
        return int(nft["is_active"]) if nft else None

    async def update_nft_price(self, nft_id: int, daily_price_nano: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "UPDATE rental_nfts SET daily_price_nano = ? WHERE id = ?",
            (daily_price_nano, nft_id),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def get_rental(self, rental_id: int) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT r.*, n.title AS nft_title, n.nft_address
            FROM nft_rentals AS r
            JOIN rental_nfts AS n ON n.id = r.nft_id
            WHERE r.id = ?
            """,
            (rental_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def get_pending_rentals(self, limit: int = 30) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in self.PENDING_STATUSES)
        conn = self.db.get_connection()
        cursor = await conn.execute(
            f"""
            SELECT r.*, n.title AS nft_title, n.nft_address
            FROM nft_rentals AS r
            JOIN rental_nfts AS n ON n.id = r.nft_id
            WHERE r.status IN ({placeholders})
            ORDER BY r.id DESC LIMIT ?
            """,
            (*self.PENDING_STATUSES, limit),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def get_user_pending_rental(
        self, user_id: int
    ) -> dict[str, Any] | None:
        placeholders = ",".join("?" for _ in self.PENDING_STATUSES)
        conn = self.db.get_connection()
        cursor = await conn.execute(
            f"""
            SELECT r.*, n.title AS nft_title, n.nft_address
            FROM nft_rentals AS r
            JOIN rental_nfts AS n ON n.id = r.nft_id
            WHERE r.user_id = ? AND r.status IN ({placeholders})
            ORDER BY r.id DESC LIMIT 1
            """,
            (user_id, *self.PENDING_STATUSES),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def count_user_active_rentals(self, user_id: int) -> int:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            "SELECT COUNT(*) AS cnt FROM nft_rentals WHERE user_id = ? AND status = 'active'",
            (user_id,),
        )
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def get_user_rentals(
        self, user_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            SELECT r.*, n.title AS nft_title, n.nft_address, n.daily_price_nano
            FROM nft_rentals AS r
            JOIN rental_nfts AS n ON n.id = r.nft_id
            WHERE r.user_id = ?
            ORDER BY r.id DESC LIMIT ?
            """,
            (user_id, limit),
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def create_rental(
        self,
        rental_uid: str,
        user_id: int,
        nft_id: int,
        duration_days: int,
        amount_nano: int,
        wallet_address: str,
    ) -> dict[str, Any] | None:
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            placeholders = ",".join("?" for _ in self.PENDING_STATUSES)
            pending = await conn.execute(
                f"""
                SELECT 1 FROM nft_rentals
                WHERE user_id = ? AND status IN ({placeholders}) LIMIT 1
                """,
                (user_id, *self.PENDING_STATUSES),
            )
            if await pending.fetchone():
                await conn.rollback()
                return None

            nft_cursor = await conn.execute(
                "SELECT 1 FROM rental_nfts WHERE id = ? AND is_active = 1",
                (nft_id,),
            )
            if not await nft_cursor.fetchone():
                await conn.rollback()
                return None

            reserved = await conn.execute(
                f"""
                SELECT 1 FROM nft_rentals
                WHERE nft_id = ? AND status IN ({placeholders}, 'active')
                LIMIT 1
                """,
                (nft_id, *self.PENDING_STATUSES),
            )
            if await reserved.fetchone():
                await conn.rollback()
                return None

            cursor = await conn.execute(
                """
                INSERT INTO nft_rentals (
                    rental_uid, user_id, nft_id, duration_days, amount_nano,
                    wallet_address, status
                ) VALUES (?, ?, ?, ?, ?, ?, 'awaiting_payment')
                """,
                (
                    rental_uid,
                    user_id,
                    nft_id,
                    duration_days,
                    amount_nano,
                    wallet_address,
                ),
            )
            rental_id = int(cursor.lastrowid)
            await conn.commit()
            return await self.get_rental(rental_id)
        except Exception:
            await conn.rollback()
            raise

    async def cancel_unpaid_rental(self, rental_id: int, user_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE nft_rentals SET status = 'cancelled'
            WHERE id = ? AND user_id = ? AND status = 'awaiting_payment'
            """,
            (rental_id, user_id),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def submit_payment_tx(self, rental_id: int, user_id: int, tx: str) -> bool:
        conn = self.db.get_connection()
        try:
            cursor = await conn.execute(
                """
                UPDATE nft_rentals
                SET payment_tx = ?, status = 'awaiting_review'
                WHERE id = ? AND user_id = ? AND status = 'awaiting_payment'
                """,
                (tx, rental_id, user_id),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except sqlite3.IntegrityError:
            await conn.rollback()
            return False

    async def approve_payment(self, rental_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE nft_rentals SET status = 'awaiting_account_link'
            WHERE id = ? AND status = 'awaiting_review'
            """,
            (rental_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def submit_account_link(
        self, rental_id: int, user_id: int, account_link: str
    ) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE nft_rentals
            SET account_link = ?, status = 'install_pending'
            WHERE id = ? AND user_id = ? AND status = 'awaiting_account_link'
            """,
            (account_link, rental_id, user_id),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def activate_rental(self, rental_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE nft_rentals
            SET status = 'active',
                activated_at = CURRENT_TIMESTAMP,
                expires_at = datetime(CURRENT_TIMESTAMP, '+' || duration_days || ' days')
            WHERE id = ? AND status = 'install_pending'
            """,
            (rental_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def mark_due_rentals_for_removal(self) -> list[dict[str, Any]]:
        conn = self.db.get_connection()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = await conn.execute(
                """
                SELECT r.id, r.rental_uid, r.user_id, r.account_link,
                    n.title AS nft_title, n.nft_address
                FROM nft_rentals AS r
                JOIN rental_nfts AS n ON n.id = r.nft_id
                WHERE r.status = 'active' AND datetime(r.expires_at) <= datetime('now')
                """
            )
            due = [dict(row) for row in await cursor.fetchall()]
            if due:
                await conn.executemany(
                    """
                    UPDATE nft_rentals SET status = 'removal_pending'
                    WHERE id = ? AND status = 'active'
                    """,
                    [(row["id"],) for row in due],
                )
            await conn.commit()
            return due
        except Exception:
            await conn.rollback()
            raise

    async def complete_rental_removal(self, rental_id: int) -> bool:
        conn = self.db.get_connection()
        cursor = await conn.execute(
            """
            UPDATE nft_rentals SET status = 'expired', account_link = NULL
            WHERE id = ? AND status = 'removal_pending'
            """,
            (rental_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0
