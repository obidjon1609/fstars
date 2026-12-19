import json
from contextlib import asynccontextmanager
from typing import Any

from bot.ui.custom_emojis import ce, ce_id
from database.pg import (
    PgConnection,
    PgTransaction,
    TS_NOW_SQL,
    create_pool,
    open_transaction,
)


DEFAULT_SETTINGS: dict[str, str] = {
    "stars_price": "250",
    "min_post_stars": "1",
    "card_number": "8600 0000 0000 0000",
    "card_holder": "Admin Name",
    "support_username": "@admin",
    "ref_enabled": "1",
    "ref_bonus_type": "purchase",
    "ref_bonus_amount": "5",
    "auto_price_enabled": "1",
    "price_markup_percent": "20",
    "nft_markup_percent": "0",
    "rent_ton_wallet": "",
    "ton_wallet": "",
    "ton_uzs_rate": "35000",
    "ton_auto_verify": "1",
    "apilarim_stars_enabled": "1",
    "apilarim_premium_enabled": "1",
    "apilarim_gifts_enabled": "1",
    "apilarim_rent_enabled": "1",
    "apilarim_nft_enabled": "1",
    "required_channel": "",
    "required_channel_link": "",
    "required_channel_title": "",
    "required_channels": "",
    "loyalty_silver_threshold": "100000",
    "loyalty_gold_threshold": "500000",
    "loyalty_platinum_threshold": "2000000",
    "logs_channel": "",
    "logs_channel_link": "",
    "logs_channel_title": "",
}

DEFAULT_PRODUCTS: list[tuple[str, str | None, str, int, int]] = [
    ("gift", "bear", "🧸 Ayiqcha", 4500, 1),
    ("gift", "heart", "💝 Yurakcha", 4500, 1),
    ("gift", "rose", "🌹 Atirgul", 6500, 1),
    ("gift", "cake", "🎂 Tort", 12000, 1),
    ("gift", "rocket", "🚀 Raketa", 12000, 1),
    ("gift", "trophy", "🏆 Kubok", 24000, 1),
    ("gift", "ring", "💍 Uzuk", 24000, 1),
    ("gift", "diamond", "💎 Olmos", 24000, 1),
    ("premium", "prem_1m", "1 oylik Premium", 45000, 1),
    ("premium", "prem_3m", "3 oylik Premium", 125000, 1),
    ("premium", "prem_6m", "6 oylik Premium", 220000, 1),
    ("premium", "prem_12m", "12 oylik Premium", 390000, 1),
    ("stars", "stars_50", "50 ⭐ Stars", 0, 1),
    ("stars", "stars_100", "100 ⭐ Stars", 0, 1),
    ("stars", "stars_250", "250 ⭐ Stars", 0, 1),
    ("stars", "stars_500", "500 ⭐ Stars", 0, 1),
    ("smm", "smm_subs_100", "100 Kanal obunachi", 9000, 1),
    ("smm", "smm_subs_500", "500 Kanal obunachi", 40000, 1),
    ("smm", "smm_views_1000", "1 000 Post ko‘rish", 5000, 1),
    ("smm", "smm_react_100", "100 Post reaksiya", 7000, 1),
    ("smm", "smm_boost_1", "1 Kanal Boost", 18000, 1),
]

LEGACY_DEFAULT_BOT_TEXTS: dict[str, str] = {
    "welcome_message": "<b>Assalomu alaykum, {full_name}!</b>\n\nTelegram Stars, sovg‘alar va Premium xizmatlar botiga xush kelibsiz.\nKerakli bo‘limni tanlang:",
    "post_stars_ask_link": "⭐ <b>Postga stars yuborish</b>\n\nOmmaviy Telegram kanal yoki guruh postining havolasini yuboring:\n<i>Masalan: https://t.me/channel/123</i>",
    "post_stars_ask_amount": "⭐ 1 ta Post Star narxi: <b>{price} so‘m</b>\nMinimal miqdor: <b>{min_stars}</b>\n\nNechta stars yubormoqchisiz? Raqam kiriting:",
    "catalog_choose_gift": "🎁 <b>Telegram Giftlar katalogi</b>\n\nSovg‘ani tanlang:",
    "catalog_choose_premium": "💎 <b>Telegram Premium tariflari</b>\n\nTarifni tanlang:",
    "catalog_choose_stars": "🌟 <b>Hisobga Stars paketlari</b>\n\nPaketni tanlang:",
    "catalog_ask_target": "👤 <b>Qabul qiluvchini kiriting</b>\n\nSovg‘a/xizmat yuboriladigan Telegram @username ni yuboring yoki o‘zingizga olish tugmasini bosing:",
    "topup_ask_amount": "💳 <b>Hisobni to‘ldirish</b>\n\nTo‘ldirmoqchi bo‘lgan summani so‘mda kiriting (minimal 1 000 so‘m):",
    "payment_invoice": "🧾 <b>Buyurtma:</b> <code>{order_uid}</code>\n📦 <b>Xizmat:</b> {item_title}\n🎯 <b>Manzil:</b> {target}\n💰 <b>To‘lov summasi:</b> <b>{amount} so‘m</b>\n\n💳 <b>Karta:</b> <code>{card_number}</code>\n👤 <b>Karta egasi:</b> {card_holder}\n\nTo‘lovni amalga oshirgach, chekni (rasm yoki PDF) shu yerga yuboring.",
    "receipt_received": "✅ <b>Chek qabul qilindi!</b>\n\nBuyurtma <code>{order_uid}</code> moderatorlarga yuborildi. Tasdiqlangandan so‘ng xabar beramiz.",
    "cabinet_text": "👤 <b>Shaxsiy kabinet</b>\n\n🆔 ID: <code>{user_id}</code>\n💰 Balans: <b>{balance} so‘m</b>\n💸 Jami xarajat: <b>{total_spent} so‘m</b>\n👥 Takliflar: <b>{referrals_count} ta</b>\n\n🆘 Qo‘llab-quvvatlash: {support_username}",
    "referral_text": "🤝 <b>Hamkorlik dasturi</b>\n\nDo‘stlaringizni taklif qiling va bonus oling!\n🎁 Joriy bonus: <b>{bonus_desc}</b>\n👥 Taklif qilgan do‘stlaringiz: <b>{referrals_count} ta</b>\n\n🔗 Sizning havolangiz:\n<code>{ref_link}</code>",
    "btn_gift": "🎁 Gift sotib olish",
    "btn_topup": "💳 Hisob to‘ldirish",
    "btn_post_stars": "⭐ Postga stars",
    "btn_premium": "💎 Telegram Premium",
    "btn_cabinet": "👤 Kabinet",
    "btn_orders": "📦 Buyurtmalarim",
    "btn_top": "🏆 Top",
    "btn_referral": "🤝 Hamkorlik",
    "btn_self": "👤 O‘zimga olish",
    "btn_cancel": "❌ Bekor qilish",
    "btn_stars_account": "🌟 Hisobga Stars",
    "btn_nft_rent": "💠 NFT'lar",
}

DEFAULT_BOT_TEXTS: list[tuple[str, str, str, str, str | None]] = [
    (
        "welcome_message",
        "message",
        "Xush kelibsiz xabari",
        f"{ce('sparkle')} <b>Assalomu alaykum, {{full_name}}!</b>\n\n"
        f"{ce('star')} Telegram Stars, {ce('gift')} sovg‘alar va {ce('diamond')} Premium xizmatlar botiga xush kelibsiz.\n"
        "Kerakli bo‘limni tanlang:",
        ce_id("sparkle"),
    ),
    (
        "post_stars_ask_link",
        "message",
        "Postga stars: havola so‘rash",
        f"{ce('star')} <b>Postga stars yuborish</b>\n\n"
        "Ommaviy Telegram kanal yoki guruh postining havolasini yuboring:\n"
        "<i>Masalan: https://t.me/channel/123</i>",
        ce_id("star"),
    ),
    (
        "post_stars_ask_amount",
        "message",
        "Postga stars: miqdor so‘rash",
        f"{ce('star')} 1 ta Post Star narxi: <b>{{price}} so‘m</b>\n"
        f"{ce('chart_up')} Minimal miqdor: <b>{{min_stars}}</b>\n\n"
        "Nechta stars yubormoqchisiz? Raqam kiriting yoki quyidagi interaktiv kalkulyatordan foydalaning:",
        ce_id("star"),
    ),
    (
        "catalog_choose_gift",
        "message",
        "Gift katalogi xabari",
        f"{ce('gift')} <b>Telegram Giftlar katalogi</b>\n\nSovg‘ani tanlang:",
        ce_id("gift"),
    ),
    (
        "catalog_choose_premium",
        "message",
        "Premium katalogi xabari",
        f"{ce('diamond')} <b>Telegram Premium tariflari</b>\n\nTarifni tanlang:",
        ce_id("diamond"),
    ),
    (
        "catalog_choose_stars",
        "message",
        "Hisobga Stars katalogi",
        f"{ce('stars')} <b>Hisobga Stars paketlari</b>\n\nPaketni tanlang:",
        ce_id("stars"),
    ),
    (
        "catalog_ask_target",
        "message",
        "Qabul qiluvchi username so‘rash",
        f"{ce('user')} <b>Qabul qiluvchini kiriting</b>\n\n"
        "Sovg‘a/xizmat yuboriladigan Telegram @username ni yuboring yoki o‘zingizga olish tugmasini bosing:",
        ce_id("user"),
    ),
    (
        "topup_ask_amount",
        "message",
        "Hisob to‘ldirish miqdori",
        f"{ce('card')} <b>Hisobni to‘ldirish</b>\n\n"
        "To‘ldirmoqchi bo‘lgan summani so‘mda kiriting (minimal 1 000 so‘m):",
        ce_id("card"),
    ),
    (
        "payment_invoice",
        "message",
        "To‘lov oynasi",
        f"{ce('memo')} <b>Buyurtma:</b> <code>{{order_uid}}</code>\n"
        f"{ce('bag')} <b>Xizmat:</b> {{item_title}}\n"
        f"{ce('target')} <b>Manzil:</b> {{target}}\n"
        f"{ce('money')} <b>To‘lov summasi:</b> <b>{{amount}} so‘m</b>\n\n"
        f"{ce('card')} <b>Karta:</b> <code>{{card_number}}</code>\n"
        f"{ce('user')} <b>Karta egasi:</b> {{card_holder}}\n\n"
        "To‘lovni amalga oshirgach, chekni (rasm yoki PDF) shu yerga yuboring.",
        ce_id("memo"),
    ),
    (
        "receipt_received",
        "message",
        "Chek qabul qilindi",
        f"{ce('check')} <b>Chek qabul qilindi!</b>\n\n"
        "Buyurtma <code>{order_uid}</code> moderatorlarga yuborildi. Tasdiqlangandan so‘ng xabar beramiz.",
        ce_id("check"),
    ),
    (
        "cabinet_text",
        "message",
        "Shaxsiy kabinet",
        f"{ce('user')} <b>Shaxsiy kabinet</b>\n\n"
        f"{ce('card')} ID: <code>{{user_id}}</code>\n"
        f"{ce('money')} Balans: <b>{{balance}} so‘m</b>\n"
        f"{ce('money_wings')} Jami xarajat: <b>{{total_spent}} so‘m</b>\n"
        f"{ce('users')} Takliflar: <b>{{referrals_count}} ta</b>\n\n"
        f"{ce('speech')} Qo‘llab-quvvatlash: {{support_username}}",
        ce_id("user"),
    ),
    (
        "referral_text",
        "message",
        "Hamkorlik dasturi",
        f"{ce('handshake')} <b>Hamkorlik dasturi</b>\n\n"
        "Do‘stlaringizni taklif qiling va bonus oling!\n"
        f"{ce('gift')} Joriy bonus: <b>{{bonus_desc}}</b>\n"
        f"{ce('users')} Taklif qilgan do‘stlaringiz: <b>{{referrals_count}} ta</b>\n\n"
        f"{ce('sparkle')} Sizning havolangiz:\n<code>{{ref_link}}</code>",
        ce_id("handshake"),
    ),
    ("btn_gift", "button", "Gift sotib olish", "Gift sotib olish", ce_id("gift")),
    ("btn_topup", "button", "Hisob to‘ldirish", "Hisob to‘ldirish", ce_id("card")),
    ("btn_post_stars", "button", "Postga stars", "Postga stars", ce_id("star")),
    ("btn_premium", "button", "Telegram Premium", "Telegram Premium", ce_id("diamond")),
    ("btn_cabinet", "button", "Kabinet", "Kabinet", ce_id("user")),
    ("btn_orders", "button", "Buyurtmalarim", "Buyurtmalarim", ce_id("bag")),
    ("btn_top", "button", "Top", "Top", ce_id("trophy")),
    ("btn_referral", "button", "Hamkorlik", "Hamkorlik", ce_id("handshake")),
    ("btn_self", "button", "O‘zimga olish", "O‘zimga olish", ce_id("user")),
    ("btn_cancel", "button", "Bekor qilish", "Bekor qilish", ce_id("cross")),
    ("btn_stars_account", "button", "Hisobga Stars", "Hisobga Stars", ce_id("stars")),
    ("btn_nft_rent", "button", "NFT'lar", "NFT'lar", ce_id("diamond")),
]


_TS = f"TEXT DEFAULT ({TS_NOW_SQL})"

SCHEMA_STATEMENTS: list[str] = [
    f"""CREATE TABLE IF NOT EXISTS users (
        user_id BIGINT PRIMARY KEY,
        username TEXT,
        full_name TEXT,
        balance DOUBLE PRECISION DEFAULT 0.0,
        total_spent DOUBLE PRECISION DEFAULT 0.0,
        referrer_id BIGINT NULL,
        referrals_count INTEGER DEFAULT 0,
        register_bonus_paid INTEGER DEFAULT 0,
        tc_account_link TEXT NULL,
        created_at {_TS}
    )""",
    """CREATE TABLE IF NOT EXISTS products (
        id BIGSERIAL PRIMARY KEY,
        category TEXT NOT NULL,
        api_code TEXT NULL,
        title TEXT NOT NULL,
        price_uzs INTEGER NOT NULL,
        is_active INTEGER DEFAULT 1
    )""",
    f"""CREATE TABLE IF NOT EXISTS orders (
        id BIGSERIAL,
        order_uid TEXT UNIQUE NOT NULL,
        user_id BIGINT NOT NULL,
        order_type TEXT NOT NULL,
        target TEXT NOT NULL,
        quantity INTEGER DEFAULT 1,
        amount_uzs INTEGER NOT NULL,
        payment_method TEXT NOT NULL,
        receipt_file_id TEXT NULL,
        receipt_unique_id TEXT UNIQUE NULL,
        external_order_id TEXT NULL,
        status TEXT NOT NULL,
        processed_by BIGINT NULL,
        admin_messages_json TEXT NULL,
        payment_tx TEXT NULL,
        item_title TEXT NULL,
        params_json TEXT NULL,
        created_at {_TS}
    )""",
    "CREATE INDEX IF NOT EXISTS idx_orders_id ON orders(id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_payment_tx ON orders(payment_tx) WHERE payment_tx IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS bot_texts (
        key TEXT PRIMARY KEY,
        category TEXT NOT NULL,
        label TEXT NOT NULL,
        value TEXT NOT NULL,
        custom_emoji_id TEXT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS system_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS audit_logs (
        id BIGSERIAL PRIMARY KEY,
        admin_id BIGINT NOT NULL,
        action TEXT NOT NULL,
        details TEXT NOT NULL,
        created_at {_TS}
    )""",
    f"""CREATE TABLE IF NOT EXISTS contests (
        id BIGSERIAL PRIMARY KEY,
        admin_id BIGINT NOT NULL,
        channel TEXT NOT NULL,
        message_id BIGINT,
        text TEXT NOT NULL,
        prize TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        winner_id BIGINT,
        created_at {_TS}
    )""",
    f"""CREATE TABLE IF NOT EXISTS contest_participants (
        contest_id BIGINT NOT NULL,
        user_id BIGINT NOT NULL,
        username TEXT,
        joined_at {_TS},
        PRIMARY KEY (contest_id, user_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS support_tickets (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        created_at {_TS},
        updated_at {_TS}
    )""",
    f"""CREATE TABLE IF NOT EXISTS support_ticket_messages (
        id BIGSERIAL PRIMARY KEY,
        ticket_id BIGINT NOT NULL,
        sender_id BIGINT NOT NULL,
        body TEXT NOT NULL,
        created_at {_TS}
    )""",
    f"""CREATE TABLE IF NOT EXISTS promo_codes (
        code TEXT PRIMARY KEY,
        credit_amount INTEGER NOT NULL,
        max_uses INTEGER NOT NULL,
        used_count INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT NULL,
        created_by BIGINT NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at {_TS}
    )""",
    f"""CREATE TABLE IF NOT EXISTS promo_redemptions (
        code TEXT NOT NULL,
        user_id BIGINT NOT NULL,
        redeemed_at {_TS},
        PRIMARY KEY (code, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS fsm_state (
        key TEXT PRIMARY KEY,
        state TEXT NULL,
        data TEXT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS admins (
        user_id BIGINT PRIMARY KEY,
        role TEXT NOT NULL DEFAULT 'admin',
        added_by BIGINT NULL,
        created_at {_TS}
    )""",
]

BACKUP_TABLES: list[str] = [
    "users",
    "products",
    "orders",
    "bot_texts",
    "system_settings",
    "audit_logs",
    "contests",
    "contest_participants",
    "support_tickets",
    "support_ticket_messages",
    "promo_codes",
    "promo_redemptions",
    "admins",
]
SERIAL_TABLES = (
    "products",
    "orders",
    "audit_logs",
    "contests",
    "support_tickets",
    "support_ticket_messages",
)


class DatabaseManager:
    """PostgreSQL (Neon) manager exposing the sqlite-style API used by repositories."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.pool = None
        self.conn: PgConnection | None = None
        self._ready = False

    async def connect(self) -> None:
        if not self.dsn:
            raise RuntimeError("DATABASE_URL is not configured")
        self.pool = create_pool(self.dsn)
        await self.pool.open(wait=True, timeout=30)
        self.conn = PgConnection(self.pool)
        await self._create_tables()
        await self._seed_defaults()

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
        self.pool = None
        self.conn = None

    def get_connection(self) -> PgConnection:
        if self.conn is None:
            raise RuntimeError("Database connection is not initialized")
        return self.conn

    @asynccontextmanager
    async def transaction(self):
        """Explicit transaction, serialized cluster-wide by an advisory lock."""
        if self.pool is None:
            raise RuntimeError("Database connection is not initialized")
        async with open_transaction(self.pool) as tx:
            yield tx

    async def create_backup_snapshot(self, dest_path: str) -> str:
        """Dump every table to a JSON file (portable logical backup)."""
        conn = self.get_connection()
        dump: dict[str, list[dict[str, Any]]] = {}
        for table in BACKUP_TABLES:
            cursor = await conn.execute(f'SELECT * FROM "{table}"')
            dump[table] = [dict(row) for row in await cursor.fetchall()]
        with open(dest_path, "w", encoding="utf-8") as fh:
            json.dump(dump, fh, ensure_ascii=False, default=str)
        return dest_path

    async def restore_from_backup(self, backup_path: str) -> dict[str, int]:
        """Replace table data with the contents of a JSON backup file."""
        with open(backup_path, "r", encoding="utf-8") as fh:
            dump = json.load(fh)
        if not isinstance(dump, dict):
            raise ValueError("Invalid backup file")
        restored: dict[str, int] = {}
        async with self.transaction() as conn:
            for table in BACKUP_TABLES:
                rows = dump.get(table)
                if not isinstance(rows, list):
                    continue
                info = await conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    (table,),
                )
                main_cols = {str(r["column_name"]) for r in await info.fetchall()}
                await conn.execute(f'DELETE FROM "{table}"')
                count = 0
                for row in rows:
                    cols = [c for c in row if c in main_cols]
                    if not cols:
                        continue
                    names = ", ".join(f'"{c}"' for c in cols)
                    marks = ", ".join("?" for _ in cols)
                    await conn.execute(
                        f'INSERT INTO "{table}" ({names}) VALUES ({marks})',
                        tuple(row[c] for c in cols),
                    )
                    count += 1
                restored[table] = count
            for table in SERIAL_TABLES:
                await conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)"
                )
            await conn.commit()
        return restored

    async def _create_tables(self) -> None:
        conn = self.get_connection()
        for statement in SCHEMA_STATEMENTS:
            await conn.execute(statement)

    async def _seed_defaults(self) -> None:
        conn = self.get_connection()
        conn = self.get_connection()
        cursor = await conn.execute(
            "SELECT key, value FROM system_settings WHERE key IN (?, ?, ?)",
            ("stars_price", "post_star_price_uzs", "stars_uzs_rate"),
        )
        existing_settings = {row["key"]: row["value"] for row in await cursor.fetchall()}
        for key, value in DEFAULT_SETTINGS.items():
            if key == "stars_price":
                continue
            await conn.execute(
                "INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        stars_price = existing_settings.get("stars_price")
        if stars_price is None:
            post_price = existing_settings.get("post_star_price_uzs")
            stars_rate = existing_settings.get("stars_uzs_rate")
            default_price = DEFAULT_SETTINGS["stars_price"]
            post_valid = bool(
                post_price and post_price.isdigit() and int(post_price) > 0
            )
            rate_valid = bool(
                stars_rate and stars_rate.isdigit() and int(stars_rate) > 0
            )
            if (
                post_valid
                and rate_valid
                and post_price == default_price
                and stars_rate != default_price
            ):
                stars_price = stars_rate
            elif post_valid:
                stars_price = post_price
            elif rate_valid:
                stars_price = stars_rate
            else:
                stars_price = DEFAULT_SETTINGS["stars_price"]
        await conn.execute(
            "INSERT INTO system_settings (key, value) VALUES ('stars_price', ?) "
            "ON CONFLICT(key) DO NOTHING",
            (stars_price,),
        )
        await conn.execute(
            "DELETE FROM system_settings WHERE key IN (?, ?)",
            ("post_star_price_uzs", "stars_uzs_rate"),
        )
        for key, category, label, value, emoji_id in DEFAULT_BOT_TEXTS:
            await conn.execute(
                "INSERT OR IGNORE INTO bot_texts (key, category, label, value, custom_emoji_id) VALUES (?, ?, ?, ?, ?)",
                (key, category, label, value, emoji_id),
            )
            legacy_val = LEGACY_DEFAULT_BOT_TEXTS.get(key)
            if legacy_val is not None:
                await conn.execute(
                    """
                    UPDATE bot_texts
                    SET value = ?, custom_emoji_id = COALESCE(custom_emoji_id, ?)
                    WHERE key = ? AND value = ? AND custom_emoji_id IS NULL
                    """,
                    (value, emoji_id, key, legacy_val),
                )
        await conn.execute(
            "UPDATE system_settings SET value = ? WHERE key = 'btn_nft_rent' AND value = ?",
            ("💠 NFT'lar", "💠 NFT ijarasi"),
        )
        await conn.execute(
            "UPDATE bot_texts SET value = ? WHERE key = 'btn_nft_rent' AND value = ?",
            ("NFT'lar", "NFT ijarasi"),
        )
        cursor = await conn.execute("SELECT COUNT(*) AS cnt FROM products")
        row = await cursor.fetchone()
        if row and row["cnt"] == 0:
            await conn.executemany(
                "INSERT INTO products (category, api_code, title, price_uzs, is_active) VALUES (?, ?, ?, ?, ?)",
                DEFAULT_PRODUCTS,
            )
        else:
            smm_cursor = await conn.execute(
                "SELECT COUNT(*) AS cnt FROM products WHERE category = 'smm'"
            )
            smm_row = await smm_cursor.fetchone()
            if smm_row and smm_row["cnt"] == 0:
                await conn.executemany(
                    "INSERT INTO products (category, api_code, title, price_uzs, is_active) VALUES (?, ?, ?, ?, ?)",
                    [p for p in DEFAULT_PRODUCTS if p[0] == "smm"],
                )
