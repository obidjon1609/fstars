import html
import json
import logging
from typing import Any
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.admin_ui import get_admin_panel, parent_menu, render_admin_panel
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_order_list_keyboard,
    admin_orders_keyboard,
    manual_fulfillment_keyboard,
    moderation_keyboard,
)
from bot.keyboards.reply import main_menu_keyboard
from bot.ui.custom_emojis import (
    EFFECT_CELEBRATION,
    ce,
    strip_custom_emojis_html,
    strip_keyboard_custom_emojis,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_text, safe_send_message
from config import Config
from database.repositories import AuditRepository, OrderRepository, UserRepository
from services.admin_service import AdminService
from services.log_service import log_order_paid
from services.order_service import APILARIM_ORDER_TYPES, OrderService
from services.referral_service import ReferralService
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()
ALLOWED_DOC_MIMES = {"application/pdf", "image/jpeg", "image/png", "image/webp"}


async def submit_receipt_to_admins(
    bot: Bot,
    message: Message,
    state: FSMContext,
    order_uid: str,
    order_repo: OrderRepository,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    file_id: str | None = None
    file_unique_id: str | None = None
    is_photo = False

    if message.photo:
        photo = message.photo[-1]
        file_id = photo.file_id
        file_unique_id = photo.file_unique_id
        is_photo = True
    elif message.document and (message.document.mime_type or "") in ALLOWED_DOC_MIMES:
        file_id = message.document.file_id
        file_unique_id = message.document.file_unique_id
        is_photo = False
    else:
        await safe_answer(
            message,
            f"{ce('warning')} Iltimos, to‘lov chekini <b>rasm</b> yoki <b>PDF fayl</b> ko‘rinishida yuboring.",
        )
        return

    if await order_repo.receipt_exists(file_unique_id):
        await safe_answer(
            message,
            f"{ce('alert')} <b>Ushbu chek avval ishlatilgan!</b>\n\nIltimos, yangi to‘lov chekini yuboring.",
        )
        return

    order = await order_repo.get_by_uid(order_uid)
    if not order or order["status"] != "pending":
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} Buyurtma topilmadi yoki allaqachon ko‘rib chiqilgan.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    if not await order_repo.set_receipt(order_uid, file_id, file_unique_id):
        await safe_answer(
            message,
            f"{ce('warning')} Chek saqlanmadi (buyurtma holati o‘zgargan yoki chek takrorlangan).",
        )
        return

    user_mention = (
        f"@{html.escape(message.from_user.username)}"
        if message.from_user and message.from_user.username
        else f"<code>{order['user_id']}</code>"
    )
    caption = (
        f"{ce('memo')} <b>Yangi to‘lov cheki!</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('user')} Foydalanuvchi: {user_mention} (<code>{order['user_id']}</code>)\n"
        f"{ce('bag')} Turi: <b>{html.escape(str(order['order_type']))}</b>\n"
        f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{int(order['amount_uzs']):,} so‘m</b>"
    )

    admin_messages: dict[str, int] = {}
    kb = moderation_keyboard(order_uid)
    for admin_id in await admin_service.admin_ids():
        try:
            if is_photo:
                sent = await bot.send_photo(
                    admin_id, photo=file_id, caption=caption, reply_markup=kb
                )
            else:
                sent = await bot.send_document(
                    admin_id, document=file_id, caption=caption, reply_markup=kb
                )
            admin_messages[str(admin_id)] = sent.message_id
        except Exception as exc:
            if "emoji" in str(exc).lower() or "premium" in str(exc).lower():
                try:
                    clean_cap = strip_custom_emojis_html(caption)
                    clean_kb = strip_keyboard_custom_emojis(kb)
                    if is_photo:
                        sent = await bot.send_photo(
                            admin_id, photo=file_id, caption=clean_cap, reply_markup=clean_kb
                        )
                    else:
                        sent = await bot.send_document(
                            admin_id, document=file_id, caption=clean_cap, reply_markup=clean_kb
                        )
                    admin_messages[str(admin_id)] = sent.message_id
                    continue
                except Exception:
                    pass
            logger.warning("Failed to send receipt to admin %s: %s", admin_id, exc)

    if admin_messages:
        await order_repo.set_admin_messages(order_uid, admin_messages)
    else:
        logger.error("No admins received receipt for order %s", order_uid)

    await state.clear()
    await safe_answer(
        message,
        text_service.get_text("receipt_received", order_uid=order_uid),
        reply_markup=main_menu_keyboard(text_service),
    )


async def _sync_admin_messages(
    bot: Bot, order: dict[str, Any], status_footer: str
) -> None:
    raw_map = order.get("admin_messages_json")
    if not raw_map:
        return
    try:
        msg_map: dict[str, int] = json.loads(raw_map)
    except Exception:
        return

    base_caption = (
        f"{ce('memo')} <b>Buyurtma:</b> <code>{html.escape(str(order['order_uid']))}</code>\n"
        f"{ce('user')} Foydalanuvchi: <code>{order['user_id']}</code>\n"
        f"{ce('bag')} Turi: <b>{html.escape(str(order['order_type']))}</b>\n"
        f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('money')} Summa: <b>{int(order['amount_uzs']):,} so‘m</b>\n\n"
        f"{status_footer}"
    )
    for admin_id_str, msg_id in msg_map.items():
        try:
            await bot.edit_message_caption(
                chat_id=int(admin_id_str),
                message_id=int(msg_id),
                caption=base_caption,
                reply_markup=None,
            )
        except Exception:
            try:
                await bot.edit_message_caption(
                    chat_id=int(admin_id_str),
                    message_id=int(msg_id),
                    caption=strip_custom_emojis_html(base_caption),
                    reply_markup=None,
                )
            except Exception:
                pass


async def _refresh_admin_order_panel(
    callback: CallbackQuery, bot: Bot, order_repo: OrderRepository
) -> None:
    panel = get_admin_panel(callback.from_user.id)
    if not panel or not panel.path.startswith("orders"):
        return

    path = (
        parent_menu(panel.path)
        if panel.path.startswith("orders:detail:")
        else panel.path
    )
    statuses = await order_repo.get_status_counts()
    if path == "orders":
        pending = [
            order
            for order in await order_repo.get_admin_orders("pending", limit=100)
            if order.get("receipt_file_id")
        ]
        text = (
            f"{ce('bag')} <b>Buyurtmalar</b>\n\n"
            f"⏳ Chek kutmoqda: <b>{len(pending)}</b>\n"
            f"🛠 Jarayonda: <b>{statuses.get('processing', 0)}</b>"
        )
        keyboard = admin_orders_keyboard(
            len(pending), statuses.get("processing", 0)
        )
    elif path in {"orders:pending", "orders:processing"}:
        status = path.rsplit(":", 1)[1]
        orders = await order_repo.get_admin_orders(status, limit=100)
        if status == "pending":
            orders = [order for order in orders if order.get("receipt_file_id")]
        text = (
            f"{ce('bag')} <b>{'Chek kutayotgan buyurtmalar' if status == 'pending' else 'Jarayondagi buyurtmalar'}</b>\n\n"
            f"Ro‘yxat: <b>{len(orders)}</b> ta"
        )
        keyboard = admin_order_list_keyboard(orders[:20], status)
    else:
        return

    await render_admin_panel(
        bot,
        callback.from_user.id,
        text,
        keyboard,
        path=path,
    )


@router.callback_query(F.data.startswith("mod_approve:"), IsAdminFilter())
async def handle_mod_approve(
    callback: CallbackQuery,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    audit_repo: AuditRepository,
    order_service: OrderService,
    referral_service: ReferralService,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    admin_id = callback.from_user.id

    async with order_service.moderation_lock:
        claimed = await order_repo.claim_pending_order(order_uid, admin_id)
        if not claimed:
            await callback.answer(
                "Bu buyurtma allaqachon boshqa admin tomonidan ko‘rib chiqilgan!",
                show_alert=True,
            )
            return
        order = await order_repo.get_by_uid(order_uid)

    if not order:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return

    admin_label = (
        f"@{html.escape(callback.from_user.username)}"
        if callback.from_user.username
        else str(admin_id)
    )
    await _sync_admin_messages(
        bot, order, f"{ce('check')} <b>Tasdiqlandi</b> — {admin_label}"
    )
    await audit_repo.log(admin_id, "approve_order", order_uid)
    await callback.answer("Buyurtma tasdiqlandi!")
    await log_order_paid(
        bot,
        config,
        order,
        str(order.get("payment_method") or "karta"),
        text_service=text_service,
    )

    order_type = order["order_type"]
    user_id = int(order["user_id"])
    amount_uzs = int(order["amount_uzs"])

    if order_type == "topup":
        await user_repo.credit_balance(user_id, float(amount_uzs))
        await order_repo.update_status(order_uid, "completed", processed_by=admin_id)
        await _refresh_admin_order_panel(callback, bot, order_repo)
        await referral_service.award_bonus_for_order(bot, user_id, amount_uzs)
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>Hisobingiz to‘ldirildi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('money')} Qo‘shilgan summa: <b>{amount_uzs:,} so‘m</b>",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception as exc:
            logger.warning("Failed to notify user on topup %s: %s", order_uid, exc)
        return

    if order_type == "post_stars":
        await user_repo.add_total_spent(user_id, float(amount_uzs))
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('hourglass')} Postga stars yuborish boshlandi...",
            )
        except Exception:
            pass
        await order_service.execute_post_stars_order(bot, order)
        await _refresh_admin_order_panel(callback, bot, order_repo)
        return

    if order_type in APILARIM_ORDER_TYPES:
        await user_repo.add_total_spent(user_id, float(amount_uzs))
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('hourglass')} NFT buyurtmasi bajarilmoqda...",
            )
        except Exception:
            pass
        await order_service.execute_apilarim_order(bot, order)
        await _refresh_admin_order_panel(callback, bot, order_repo)
        return

    await user_repo.add_total_spent(user_id, float(amount_uzs))
    await order_repo.update_status(order_uid, "processing", processed_by=admin_id)
    await _refresh_admin_order_panel(callback, bot, order_repo)
    try:
        await safe_send_message(
            bot,
            user_id,
            f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} Adminlar buyurtmangizni bajarishga kirishdi.",
        )
    except Exception:
        pass

    fulfillment_text = (
        f"{ce('target')} <b>Qo‘lda bajarish uchun buyurtma</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('bag')} Turi: <b>{html.escape(str(order_type))}</b>\n"
        f"{ce('user')} Qabul qiluvchi: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
    )
    kb = manual_fulfillment_keyboard(order_uid)
    for aid in await admin_service.admin_ids():
        try:
            await safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
        except Exception:
            pass


@router.callback_query(F.data.startswith("mod_reject:"), IsAdminFilter())
async def handle_mod_reject(
    callback: CallbackQuery,
    bot: Bot,
    order_repo: OrderRepository,
    audit_repo: AuditRepository,
    order_service: OrderService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    admin_id = callback.from_user.id

    async with order_service.moderation_lock:
        claimed = await order_repo.claim_pending_order(order_uid, admin_id)
        if not claimed:
            await callback.answer(
                "Bu buyurtma allaqachon ko‘rib chiqilgan!",
                show_alert=True,
            )
            return
        await order_repo.update_status(order_uid, "rejected", processed_by=admin_id)
        order = await order_repo.get_by_uid(order_uid)

    if not order:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return

    admin_label = (
        f"@{html.escape(callback.from_user.username)}"
        if callback.from_user.username
        else str(admin_id)
    )
    await _sync_admin_messages(
        bot, order, f"{ce('cross')} <b>Rad etildi</b> — {admin_label}"
    )
    await audit_repo.log(admin_id, "reject_order", order_uid)
    await callback.answer("Buyurtma rad etildi.")
    await _refresh_admin_order_panel(callback, bot, order_repo)

    try:
        await safe_send_message(
            bot,
            int(order["user_id"]),
            f"{ce('cross')} <b>To‘lov rad etildi</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            "Agar xatolik bo‘lsa, qo‘llab-quvvatlash xizmatiga murojaat qiling.",
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("mod_complete:"), IsAdminFilter())
async def handle_mod_complete(
    callback: CallbackQuery,
    bot: Bot,
    order_repo: OrderRepository,
    audit_repo: AuditRepository,
    referral_service: ReferralService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    admin_id = callback.from_user.id
    if not await order_repo.complete_processing_order(order_uid, admin_id):
        await callback.answer("Buyurtma allaqachon ko‘rib chiqilgan!", show_alert=True)
        return
    await audit_repo.log(admin_id, "manual_complete_order", order_uid)
    await _refresh_admin_order_panel(callback, bot, order_repo)
    await referral_service.award_bonus_for_order(
        bot, int(order["user_id"]), int(order["amount_uzs"])
    )

    admin_label = (
        f"@{html.escape(callback.from_user.username)}"
        if callback.from_user.username
        else str(admin_id)
    )
    if callback.message:
        try:
            existing_html = getattr(callback.message, "html_text", None) or getattr(
                callback.message, "caption_html", None
            ) or ""
            await safe_edit_text(
                callback.message,
                f"{existing_html}\n\n{ce('check')} <b>Bajarildi deb belgilandi</b> — {admin_label}".lstrip(),
                reply_markup=None,
            )
        except Exception:
            pass

    await callback.answer("Buyurtma bajarildi deb belgilandi!")
    try:
        await safe_send_message(
            bot,
            int(order["user_id"]),
            f"{ce('party')} <b>Buyurtmangiz bajarildi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
            "Xaridingiz uchun rahmat!",
            message_effect_id=EFFECT_CELEBRATION,
        )
    except Exception:
        pass
