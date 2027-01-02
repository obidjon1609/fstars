import os
from pathlib import Path
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch, AsyncMock
from tempfile import TemporaryDirectory
import sqlite3
import shutil

from database.db import DatabaseManager
from database.volume_start import approved_snapshot, install_snapshot, protect_volume


class CutoverTests(IsolatedAsyncioTestCase):
    def test_only_recent_backup_reply_by_primary_admin(self):
        date = datetime.now(timezone.utc)
        admin = NS(id=901)
        chat = NS(type="private",id=901)
        doc = NS(file_name="bot_backup.db",file_size=40000)
        backup = NS(chat=chat,from_user=NS(id=202),date=date,document=doc)
        reply = NS(chat=chat,from_user=admin,text="/restore_fstars",reply_to_message=backup,date=date)
        now = date.timestamp()+5
        self.assertIs(approved_snapshot(reply,901,202,now),doc)
        self.assertIsNone(approved_snapshot(reply,901,222,now))
        self.assertIsNone(approved_snapshot(reply,901,202,now+4000))
        self.assertIsNone(approved_snapshot(reply,902,202,now))
        chat.type="group"
        self.assertIsNone(approved_snapshot(reply,901,202,now))
        chat.type="private"
        reply.text="/start"
        self.assertIsNone(approved_snapshot(reply,901,202,now))

    def test_previous_daily_and_manual_snapshots_require_fresh_direct_approval(self):
        date = datetime.now(timezone.utc)
        chat = NS(type="private", id=901)
        doc = NS(file_name="bot_daily_backup.db", file_size=120000)
        original = NS(chat=chat, from_user=NS(id=202), date=date-timedelta(days=1), document=doc)
        message = NS(chat=chat, from_user=NS(id=901), date=date,
                     text="/restore_fstars", reply_to_message=original)
        def check():
            return approved_snapshot(message, 901, 202, date.timestamp()+1)
        self.assertIs(check(), doc)
        doc.file_name = "bot_backup.db"
        self.assertIs(check(), doc)
        original.forward_origin = NS()
        self.assertIsNone(check())
        original.forward_origin = None
        message.date = date - timedelta(minutes=11)
        self.assertIsNone(check())
        message.date = date
        doc.file_name = "other.db"
        self.assertIsNone(check())
        doc.file_name = "bot_daily_backup.db"
        original.from_user = NS(id=901)
        self.assertIsNone(check())
        message.reply_to_message = None
        self.assertIsNone(check())

    async def test_closed_when_missing_volume_empty_or_corrupt(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, FSTARS_PROTECT_DB="1",RAILWAY_VOLUME_MOUNT_PATH=tmp):
            target=Path(tmp)/"bot.db"
            cfg=NS(db_path=str(target),primary_admin_id=None)
            with self.assertRaises(RuntimeError):
                await protect_volume(cfg)
            self.assertFalse(target.exists())
            cfg.db_path=str(Path(tmp)/"elsewhere"/"bot.db")
            with self.assertRaises(RuntimeError):
                await protect_volume(cfg)
            src=Path(tmp)/"broken"
            src.write_bytes(b"not a database")
            bot=NS(download=AsyncMock(side_effect=lambda doc,destination: shutil.copyfile(src,destination)))
            with self.assertRaises(sqlite3.DatabaseError):
                await install_snapshot(bot,NS(file_size=src.stat().st_size),target)
            self.assertFalse(target.exists())
            db=DatabaseManager(str(target))
            await db.connect()
            await db.close()
            with self.assertRaises(ValueError):
                await protect_volume(NS(db_path=str(target)))

    async def test_import_before_schema_upgrade_preserves_balances_and_orders(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, FSTARS_PROTECT_DB="1",RAILWAY_VOLUME_MOUNT_PATH=tmp):
            src=Path(tmp)/"snapshot.db"
            target=Path(tmp)/"persistent.db"
            db=DatabaseManager(str(Path(tmp)/"service.db"))
            await db.connect()
            conn=db.get_connection()
            await conn.execute("INSERT INTO users(user_id,balance,total_spent) VALUES(123,34567,21000)")
            await conn.execute("""INSERT INTO orders(order_uid,user_id,order_type,target,amount_uzs,payment_method,status)
                VALUES('existing',123,'stars','user',21000,'balance','completed')""")
            await conn.execute("UPDATE system_settings SET value='210' WHERE key='stars_price'")
            for table in ("flow_payments","bot_provider_pending","rental_display"):
                await conn.execute(f"DROP TABLE {table}")
            await db.create_backup_snapshot(str(src))
            await db.close()
            bot=NS(download=AsyncMock(side_effect=lambda doc,destination: shutil.copyfile(src,destination)))
            doc=NS(file_size=src.stat().st_size)
            await install_snapshot(bot,doc,target)
            with self.assertRaises(FileExistsError):
                await install_snapshot(bot,doc,target)
            cfg=NS(db_path=str(target))
            for _ in range(2):
                await protect_volume(cfg)
                db=DatabaseManager(cfg.db_path)
                await db.connect()
                try:
                    conn=db.get_connection()
                    user=await (await conn.execute("SELECT balance,total_spent FROM users WHERE user_id=123")).fetchone()
                    self.assertEqual(tuple(user),(34567,21000))
                    order=await (await conn.execute("SELECT amount_uzs,status FROM orders WHERE order_uid='existing'")).fetchone()
                    self.assertEqual(tuple(order),(21000,"completed"))
                    price=await (await conn.execute("SELECT value FROM system_settings WHERE key='stars_price'")).fetchone()
                    self.assertEqual(price[0],"210")
                    for table in ("flow_payments","bot_provider_pending","rental_display"):
                        await conn.execute(f"SELECT 1 FROM {table}")
                finally:
                    await db.close()
