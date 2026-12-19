import logging
import os
import tempfile
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot.admin_ui import render_admin_panel
from bot.filters import IsAdminFilter
from bot.keyboards.inline import admin_backup_keyboard
from bot.ui.custom_emojis import ce
from database.db import DatabaseManager
from services.admin_service import AdminService
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()


@router.callback_query(F.data == "admin:go:backup", IsAdminFilter())
async def admin_go_backup(
    callback: CallbackQuery,
    admin_service: AdminService,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('lock')} <b>Baza zaxirasi</b>\n\n"
            "Faqat super adminlar baza zaxirasini boshqaradi.",
            path="backup",
            message=callback.message,
        )
        await callback.answer()
        return
    text = (
        f"{ce('inbox')} <b>Baza zaxirasi</b>\n\n"
        "Bot har kuni yarim tunda bazaning nusxasini primary admin'ga yuboradi.\n\n"
        f"{ce('outbox')} <b>Backup yaratish</b> — joriy bazaning nusxasini hoziroq yuboradi. "
        "Deploy'dan oldin bosing — shunda oxirgi o'zgarishlar ham saqlanadi.\n\n"
        f"{ce('refresh')} <b>Tiklash</b> — menga oxirgi <code>bot_daily_backup.json</code> "
        "yoki <code>bot_manual_backup.json</code> faylini yuboring, baza avtomatik tiklanadi."
    )
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        text,
        admin_backup_keyboard(),
        path="backup",
        message=callback.message,
    )
    await callback.answer()


@router.callback_query(F.data == "adm_backup:now", IsAdminFilter())
async def admin_backup_now(
    callback: CallbackQuery,
    db: DatabaseManager,
    admin_service: AdminService,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await callback.answer("Faqat super admin.", show_alert=True)
        return
    tmp_path = os.path.join(
        tempfile.gettempdir(), f"fstars_manual_{os.getpid()}.json"
    )
    try:
        await callback.answer("Backup yaratilmoqda...")
        await db.create_backup_snapshot(tmp_path)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        await callback.message.answer_document(
            FSInputFile(tmp_path, filename="bot_manual_backup.json"),
            caption=(
                f"{ce('inbox')} Qo‘lda olingan baza nusxasi — {stamp}\n"
                "Tiklash uchun bu faylni botga qayta yuboring."
            ),
        )
    except Exception:
        logger.exception("Manual backup failed")
        await callback.answer("Backup yaratib bo‘lmadi.", show_alert=True)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@router.message(IsAdminFilter(), F.document)
async def restore_db_from_document(
    message: Message,
    bot: Bot,
    db: DatabaseManager,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    document = message.document
    file_name = (document.file_name or "").lower()
    if not file_name.endswith(".json"):
        return
    if not await admin_service.is_super(message.from_user.id):
        await message.answer("Faqat super admin baza tiklay oladi.")
        return

    tmp_path = os.path.join(
        tempfile.gettempdir(), f"fstars_restore_{document.file_unique_id}.json"
    )
    try:
        await message.answer("Baza tiklanmoqda, kuting...")
        await bot.download(document, destination=tmp_path)
        restored = await db.restore_from_backup(tmp_path)
        await text_service.refresh()
        total = sum(restored.values())
        logger.info("Database restored from %s: %s", file_name, restored)
        await message.answer(
            f"✅ Baza muvaffaqiyatli tiklandi.\nJami {total:,} yozuv tiklandi."
        )
    except Exception:
        logger.exception("Database restore failed for %s", file_name)
        await message.answer("❌ Baza tiklashda xatolik yuz berdi. Loglarni tekshiring.")
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
