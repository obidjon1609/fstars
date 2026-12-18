import html
import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.admin_ui import delete_admin_input, render_admin_panel
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_admin_role_keyboard,
    admin_admins_keyboard,
    admin_hub_keyboard,
    admin_input_keyboard,
)
from bot.states import AdminState
from bot.ui.custom_emojis import ce
from database.repositories import AuditRepository
from services.admin_service import AdminService


logger = logging.getLogger(__name__)
router = Router()


def _admin_label(admin: dict) -> str:
    if admin.get("username"):
        return f"@{admin['username']}"
    if admin.get("full_name"):
        return html.escape(str(admin["full_name"]))
    return f"ID:{admin['user_id']}"


async def render_admins_panel(
    bot: Bot,
    viewer_id: int,
    admin_service: AdminService,
    *,
    message: Message | None = None,
    chat_id: int | None = None,
) -> None:
    if not await admin_service.is_super(viewer_id):
        await render_admin_panel(
            bot,
            viewer_id,
            f"{ce('lock')} <b>Adminlar bo‘limi</b>\n\n"
            "Faqat super adminlar adminlarni boshqara oladi.",
            admin_hub_keyboard(),
            path="admins",
            message=message,
            chat_id=chat_id,
        )
        return
    admins = await admin_service.list_admins()
    lines = [f"{ce('users')} <b>Adminlar</b>\n"]
    for admin in admins:
        role = "👑 Super admin" if admin["role"] == "super" else "🛡 Admin"
        env = " · env" if admin.get("env") else ""
        lines.append(f"{role} — {_admin_label(admin)} (<code>{admin['user_id']}</code>){env}")
    text = "\n".join(lines) + "\n\nRolni o‘zgartirish uchun adminning nomiga bosing."
    await render_admin_panel(
        bot,
        viewer_id,
        text,
        admin_admins_keyboard(admins, viewer_id),
        path="admins",
        message=message,
        chat_id=chat_id,
    )


@router.callback_query(F.data == "admin:go:admins", IsAdminFilter())
async def admin_go_admins(
    callback: CallbackQuery,
    admin_service: AdminService,
) -> None:
    await render_admins_panel(
        callback.bot,
        callback.from_user.id,
        admin_service,
        message=callback.message,
    )
    await callback.answer()


@router.callback_query(F.data == "adm_admin:add", IsAdminFilter())
async def admin_add_start(
    callback: CallbackQuery,
    state: FSMContext,
    admin_service: AdminService,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await callback.answer("Faqat super admin.", show_alert=True)
        return
    await state.set_state(AdminState.admin_waiting_id)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('user')} <b>Yangi admin</b>\n\n"
        "Admin qilinadigan foydalanuvchining Telegram ID raqamini yuboring:",
        admin_input_keyboard(),
        path="admins",
        message=callback.message,
    )
    await callback.answer()


@router.message(
    AdminState.admin_waiting_id, F.text, ~F.text.startswith("/"), IsAdminFilter()
)
async def admin_add_got_id(
    message: Message,
    state: FSMContext,
    admin_service: AdminService,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) <= 0:
        await render_admin_panel(
            message.bot,
            message.from_user.id,
            f"{ce('warning')} Iltimos, to‘g‘ri Telegram ID raqamini yuboring.",
            admin_input_keyboard(),
            path="admins",
            chat_id=message.chat.id,
        )
        await delete_admin_input(message)
        return
    user_id = int(raw)
    await state.update_data(pending_admin_id=user_id)
    await state.set_state(None)
    await render_admin_panel(
        message.bot,
        message.from_user.id,
        f"{ce('users')} <b>Admin roli</b>\n\n"
        f"<code>{user_id}</code> uchun rolni tanlang:",
        admin_admin_role_keyboard(user_id),
        path="admins",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.callback_query(F.data.startswith("adm_admin:role_set:"), IsAdminFilter())
async def admin_role_set(
    callback: CallbackQuery,
    state: FSMContext,
    admin_service: AdminService,
    audit_repo: AuditRepository,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await callback.answer("Faqat super admin.", show_alert=True)
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer("Noto‘g‘ri ma’lumot.", show_alert=True)
        return
    try:
        target_id = int(parts[2])
    except ValueError:
        await callback.answer("Noto‘g‘ri ID.", show_alert=True)
        return
    role = parts[3]
    if role not in {"super", "admin"}:
        await callback.answer("Noto‘g‘ri rol.", show_alert=True)
        return
    await admin_service.add_admin(target_id, role, callback.from_user.id)
    await audit_repo.log(
        callback.from_user.id,
        "admin_add",
        f"target={target_id},role={role}",
    )
    await state.clear()
    await render_admins_panel(
        callback.bot,
        callback.from_user.id,
        admin_service,
        message=callback.message,
    )
    await callback.answer("Admin saqlandi.")


@router.callback_query(F.data.startswith("adm_admin:role:"), IsAdminFilter())
async def admin_role_toggle(
    callback: CallbackQuery,
    admin_service: AdminService,
    audit_repo: AuditRepository,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await callback.answer("Faqat super admin.", show_alert=True)
        return
    try:
        target_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri ID.", show_alert=True)
        return
    current = await admin_service.role(target_id)
    if current is None:
        await callback.answer("Admin topilmadi.", show_alert=True)
        return
    if target_id in set(admin_service.config.admin_ids):
        await callback.answer("ENV admin rolini o‘zgartirib bo‘lmaydi.", show_alert=True)
        return
    new_role = "admin" if current == "super" else "super"
    ok = await admin_service.set_role(target_id, new_role)
    if not ok:
        await callback.answer("Rolni o‘zgartirib bo‘lmadi.", show_alert=True)
        return
    await audit_repo.log(
        callback.from_user.id,
        "admin_role",
        f"target={target_id},{current}->{new_role}",
    )
    await render_admins_panel(
        callback.bot,
        callback.from_user.id,
        admin_service,
        message=callback.message,
    )
    await callback.answer(f"Rol: {new_role}")


@router.callback_query(F.data.startswith("adm_admin:remove:"), IsAdminFilter())
async def admin_remove(
    callback: CallbackQuery,
    admin_service: AdminService,
    audit_repo: AuditRepository,
) -> None:
    if not await admin_service.is_super(callback.from_user.id):
        await callback.answer("Faqat super admin.", show_alert=True)
        return
    try:
        target_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri ID.", show_alert=True)
        return
    if target_id == callback.from_user.id:
        await callback.answer("O‘zingizni o‘chirib bo‘lmaydi.", show_alert=True)
        return
    if target_id in set(admin_service.config.admin_ids):
        await callback.answer("ENV adminni o‘chirib bo‘lmaydi.", show_alert=True)
        return
    ok = await admin_service.remove_admin(target_id)
    if not ok:
        await callback.answer("Admin topilmadi.", show_alert=True)
        return
    await audit_repo.log(callback.from_user.id, "admin_remove", f"target={target_id}")
    await render_admins_panel(
        callback.bot,
        callback.from_user.id,
        admin_service,
        message=callback.message,
    )
    await callback.answer("Admin o‘chirildi.")
