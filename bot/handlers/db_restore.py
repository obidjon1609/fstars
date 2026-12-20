import logging
import os
import tempfile

from aiogram import Bot, F, Router
from aiogram.types import Message

from bot.filters import IsAdminFilter
from database.db import DatabaseManager
from services.admin_service import AdminService
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()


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
    if not file_name.endswith(".db"):
        return
    if not await admin_service.is_super(message.from_user.id):
        await message.answer("Faqat super admin baza tiklay oladi.")
        return

    tmp_path = os.path.join(
        tempfile.gettempdir(), f"fstars_restore_{document.file_unique_id}.db"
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
