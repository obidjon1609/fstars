import os
import aiosqlite


DEFAULT_SETTINGS: dict[str, str] = {
    "post_star_price_uzs": "250",
    "min_post_stars": "1",
    "card_number": "8600 0000 0000 0000",
    "card_holder": "Admin Name",
    "support_username": "@admin",
    "ref_enabled": "1",
    "ref_bonus_type": "purchase",
    "ref_bonus_amount": "5",
    "auto_price_enabled": "1",
    "price_markup_percent": "20",
    "rent_ton_wallet": "",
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
    ("stars", "stars_50", "50 ⭐ Stars", 14000, 1),
    ("stars", "stars_100", "100 ⭐ Stars", 27000, 1),
    ("stars", "stars_250", "250 ⭐ Stars", 65000, 1),
    ("stars", "stars_500", "500 ⭐ Stars", 125000, 1),
]

DEFAULT_BOT_TEXTS: list[tuple[str, str, str, str, str | None]] = [
    (
        "welcome_message",
        "message",
        "Xush kelibsiz xabari",
        "<b>Assalomu alaykum, {full_name}!</b>\n\nTelegram Stars, sovg‘alar va Premium xizmatlar botiga xush kelibsiz.\nKerakli bo‘limni tanlang:",
        None,
    ),
    (
        "post_stars_ask_link",
        "message",
        "Postga stars: havola so‘rash",
        "⭐ <b>Postga stars yuborish</b>\n\nOmmaviy Telegram kanal yoki guruh postining havolasini yuboring:\n<i>Masalan: https://t.me/channel/123</i>",
        None,
    ),
    (
        "post_stars_ask_amount",
        "message",
        "Postga stars: miqdor so‘rash",
        "⭐ 1 ta Post Star narxi: <b>{price} so‘m</b>\nMinimal miqdor: <b>{min_stars}</b>\n\nNechta stars yubormoqchisiz? Raqam kiriting:",
        None,
    ),
    (
        "catalog_choose_gift",
        "message",
        "Gift katalogi xabari",
        "🎁 <b>Telegram Giftlar katalogi</b>\n\nSovg‘ani tanlang:",
        None,
    ),
    (
        "catalog_choose_premium",
        "message",
        "Premium katalogi xabari",
        "💎 <b>Telegram Premium tariflari</b>\n\nTarifni tanlang:",
        None,
    ),
    (
        "catalog_choose_stars",
        "message",
        "Hisobga Stars katalogi",
        "🌟 <b>Hisobga Stars paketlari</b>\n\nPaketni tanlang:",
        None,
    ),
    (
        "catalog_ask_target",
        "message",
        "Qabul qiluvchi username so‘rash",
        "👤 <b>Qabul qiluvchini kiriting</b>\n\nSovg‘a/xizmat yuboriladigan Telegram @username ni yuboring yoki o‘zingizga olish tugmasini bosing:",
        None,
    ),
    (
        "topup_ask_amount",
        "message",
        "Hisob to‘ldirish miqdori",
        "💳 <b>Hisobni to‘ldirish</b>\n\nTo‘ldirmoqchi bo‘lgan summani so‘mda kiriting (minimal 1 000 so‘m):",
        None,
    ),
    (
        "payment_invoice",
        "message",
        "To‘lov oynasi",
        "🧾 <b>Buyurtma:</b> <code>{order_uid}</code>\n📦 <b>Xizmat:</b> {item_title}\n🎯 <b>Manzil:</b> {target}\n💰 <b>To‘lov summasi:</b> <b>{amount} so‘m</b>\n\n💳 <b>Karta:</b> <code>{card_number}</code>\n👤 <b>Karta egasi:</b> {card_holder}\n\nTo‘lovni amalga oshirgach, chekni (rasm yoki PDF) shu yerga yuboring.",
        None,
    ),
    (
        "receipt_received",
        "message",
        "Chek qabul qilindi",
        "✅ <b>Chek qabul qilindi!</b>\n\nBuyurtma <code>{order_uid}</code> moderatorlarga yuborildi. Tasdiqlangandan so‘ng xabar beramiz.",
        None,
    ),
    (
        "cabinet_text",
        "message",
        "Shaxsiy kabinet",
        "👤 <b>Shaxsiy kabinet</b>\n\n🆔 ID: <code>{user_id}</code>\n💰 Balans: <b>{balance} so‘m</b>\n💸 Jami xarajat: <b>{total_spent} so‘m</b>\n👥 Takliflar: <b>{referrals_count} ta</b>\n\n🆘 Qo‘llab-quvvatlash: {support_username}",
        None,
    ),
    (
        "referral_text",
        "message",
        "Hamkorlik dasturi",
        "🤝 <b>Hamkorlik dasturi</b>\n\nDo‘stlaringizni taklif qiling va bonus oling!\n🎁 Joriy bonus: <b>{bonus_desc}</b>\n👥 Taklif qilgan do‘stlaringiz: <b>{referrals_count} ta</b>\n\n🔗 Sizning havolangiz:\n<code>{ref_link}</code>",
        None,
    ),
    ("btn_gift", "button", "Gift sotib olish", "🎁 Gift sotib olish", None),
    ("btn_topup", "button", "Hisob to‘ldirish", "💳 Hisob to‘ldirish", None),
    ("btn_post_stars", "button", "Postga stars", "⭐ Postga stars", None),
    ("btn_premium", "button", "Telegram Premium", "💎 Telegram Premium", None),
    ("btn_cabinet", "button", "Kabinet", "👤 Kabinet", None),
    ("btn_orders", "button", "Buyurtmalarim", "📦 Buyurtmalarim", None),
    ("btn_top", "button", "Top", "🏆 Top", None),
    ("btn_referral", "button", "Hamkorlik", "🤝 Hamkorlik", None),
    ("btn_self", "button", "O‘zimga olish", "👤 O‘zimga olish", None),
    ("btn_cancel", "button", "Bekor qilish", "❌ Bekor qilish", None),
    ("btn_stars_account", "button", "Hisobga Stars", "🌟 Hisobga Stars", None),
    ("btn_nft_rent", "button", "NFT ijarasi", "💠 NFT ijarasi", None),
]


class DatabaseManager:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self.conn = await aiosqlite.connect(self.db_path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL;")
        await self.conn.execute("PRAGMA synchronous=NORMAL;")
        await self.conn.execute("PRAGMA foreign_keys=ON;")
        await self._create_tables()
        await self._seed_defaults()
        await self.conn.commit()

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    def get_connection(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("Database connection is not initialized")
        return self.conn

    async def _create_tables(self) -> None:
        conn = self.get_connection()
        await conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                balance REAL DEFAULT 0.0,
                total_spent REAL DEFAULT 0.0,
                referrer_id INTEGER NULL,
                referrals_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                api_code TEXT NULL,
                title TEXT NOT NULL,
                price_uzs INTEGER NOT NULL,
                is_active INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS orders (
                order_uid TEXT UNIQUE NOT NULL,
                user_id INTEGER NOT NULL,
                order_type TEXT NOT NULL,
                target TEXT NOT NULL,
                quantity INTEGER DEFAULT 1,
                amount_uzs INTEGER NOT NULL,
                payment_method TEXT NOT NULL,
                receipt_file_id TEXT NULL,
                receipt_unique_id TEXT UNIQUE NULL,
                external_order_id TEXT NULL,
                status TEXT NOT NULL,
                processed_by INTEGER NULL,
                admin_messages_json TEXT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS bot_texts (
                key TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                label TEXT NOT NULL,
                value TEXT NOT NULL,
                custom_emoji_id TEXT NULL
            );

            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS rental_nfts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                nft_address TEXT NOT NULL UNIQUE,
                daily_price_nano INTEGER NOT NULL CHECK (daily_price_nano > 0),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS nft_rentals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rental_uid TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                nft_id INTEGER NOT NULL REFERENCES rental_nfts(id),
                duration_days INTEGER NOT NULL CHECK (duration_days BETWEEN 1 AND 365),
                amount_nano INTEGER NOT NULL CHECK (amount_nano > 0),
                wallet_address TEXT NOT NULL,
                payment_tx TEXT UNIQUE NULL,
                account_link TEXT NULL,
                status TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                activated_at TIMESTAMP NULL,
                expires_at TIMESTAMP NULL
            );

            CREATE INDEX IF NOT EXISTS idx_nft_rentals_user_status
                ON nft_rentals(user_id, status);
            CREATE INDEX IF NOT EXISTS idx_nft_rentals_expiry
                ON nft_rentals(status, expires_at);
            """
        )

    async def _seed_defaults(self) -> None:
        conn = self.get_connection()
        for key, value in DEFAULT_SETTINGS.items():
            await conn.execute(
                "INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        for key, category, label, value, emoji_id in DEFAULT_BOT_TEXTS:
            await conn.execute(
                "INSERT OR IGNORE INTO bot_texts (key, category, label, value, custom_emoji_id) VALUES (?, ?, ?, ?, ?)",
                (key, category, label, value, emoji_id),
            )
        cursor = await conn.execute("SELECT COUNT(*) AS cnt FROM products")
        row = await cursor.fetchone()
        if row and row["cnt"] == 0:
            await conn.executemany(
                "INSERT INTO products (category, api_code, title, price_uzs, is_active) VALUES (?, ?, ?, ?, ?)",
                DEFAULT_PRODUCTS,
            )
