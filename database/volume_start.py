"""One-time, fail-closed cutover from Railway ephemeral SQLite to a mounted volume."""
import asyncio
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from aiogram import Bot

log = logging.getLogger(__name__)
REQUIRED = {
    "users": {"user_id", "balance", "total_spent"},
    "orders": {"order_uid", "user_id", "amount_uzs", "status"},
    "products": {"id", "price_uzs"},
    "system_settings": {"key", "value"},
    "bot_texts": {"key", "value"},
    "admins": {"user_id"},
}


def validate(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, columns in REQUIRED.items():
            if table not in tables or not columns.issubset(
                row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')
            ):
                raise ValueError("Incomplete FStars schema")
        if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("Empty users table")
        if not conn.execute("SELECT 1 FROM system_settings WHERE key='stars_price'").fetchone():
            raise ValueError("Missing price settings")
    finally:
        conn.close()


def approved_snapshot(message, admin, bot_id, now):
    if not message or not message.from_user or message.from_user.id != admin:
        return None
    if message.chat.type != "private" or message.chat.id != admin or message.text != "/restore_fstars":
        return None
    original = message.reply_to_message
    if not original or original.chat.id != admin or not original.from_user or original.from_user.id != bot_id:
        return None
    # An outage can outlast the backup interval. Require fresh approval, not a new
    # snapshot from the stopped service. Only accept the bot's original document.
    if not 0 <= now - message.date.timestamp() <= 600 or original.date > message.date:
        return None
    if getattr(original, "forward_origin", None) or getattr(message, "forward_origin", None):
        return None
    doc = original.document
    if doc and doc.file_name in {"bot_backup.db", "bot_daily_backup.db"} and 0 < (doc.file_size or 0) <= 20*1024*1024:
        return doc
    return None


async def install_snapshot(bot, doc, destination):
    # Keep the snapshot on the same filesystem. Link only after a complete, verified download.
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        candidate = Path(folder) / "source.db"
        await bot.download(doc, destination=candidate)
        with candidate.open("rb") as stream:
            if os.fstat(stream.fileno()).st_size != doc.file_size:
                raise ValueError("Incomplete download")
            os.fsync(stream.fileno())
        await asyncio.to_thread(validate, candidate)
        os.link(candidate, destination)  # never replace a live database
        log.info("FStars snapshot validated and installed on persistent storage")


async def protect_volume(config):
    if os.getenv("FSTARS_PROTECT_DB") != "1":
        return
    mount = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    path = Path(config.db_path)
    if not mount or not path.is_absolute() or path.parent.resolve() != Path(mount).resolve() or not path.parent.is_dir():
        raise RuntimeError("FStars DB must be on the attached Railway volume")
    if path.exists():
        await asyncio.to_thread(validate, path)
        return
    if any(Path(str(path)+suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise RuntimeError("Found SQLite sidecars without the database; refusing to overwrite")
    admin = config.primary_admin_id
    if not admin:
        raise RuntimeError("Primary admin is required to restore FStars")
    log.warning("FSTARS_WAITING_FOR_SNAPSHOT: sales closed until primary admin confirms backup")
    async with Bot(token=config.bot_token) as bot:
        while True:
            try:
                # Do not advance the offset. Let the regular dispatcher receive all queued updates.
                events = await bot.get_updates(limit=100, timeout=15, request_timeout=25)
                for event in reversed(events):
                    doc = approved_snapshot(event.message, admin, bot.id, time.time())
                    if doc:
                        await install_snapshot(bot, doc, path)
                        log.info("Restored bot-issued snapshot dated %s", event.message.reply_to_message.date.isoformat())
                        return
            except Exception as exc:
                log.warning("FStars snapshot not ready (%s)", type(exc).__name__)
            await asyncio.sleep(4)
