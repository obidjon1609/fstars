import html
import logging
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery
from bot.keyboards.inline import (
    manual_fulfillment_keyboard,
    payment_keyboard,
    ton_payment_keyboard,
)
from bot.keyboards.reply import main_menu_keyboard
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce, rich_ce
from bot.ui.rich_views import (
    bot_send_rich_or_fallback,
    build_panel_rich_message,
    safe_edit_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_text, safe_send_message
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.admin_service import AdminService
from services.log_service import log_order_paid
from services.order_service import APILARIM_ORDER_TYPES, OrderService
from services.pricing_service import getStarsPrice
from services.referral_service import ReferralService
from services.rent_utils import format_ton
from services.text_service import TextService
from services.ton_service import (
    TonService,
    build_ton_transfer_link,
    uzs_to_nano_ton,
    uzs_to_stars,
)


logger = logging.getLogger(__name__)
router = Router()


def _get_ton_wallet(text_service: TextService) -> str:
    return (
        text_service.get_setting("ton_wallet")
        or text_service.get_setting("rent_ton_wallet")
        or ""
    ).strip()


async def _fulfill_paid_order(
    bot: Bot,
    config: Config,
    order: dict,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    order_service: OrderService,
    referral_service: ReferralService,
    method_label: str,
    target_chat_id: int,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    order_uid = str(order["order_uid"])
    order_type = str(order["order_type"])
    user_id = int(order["user_id"])
    amount_uzs = int(order["amount_uzs"])

    payer = await user_repo.get_by_id(user_id)
    await log_order_paid(bot, config, order, method_label, payer, text_service)

    if order_type == "topup":
        await user_repo.credit_balance(user_id, float(amount_uzs))
        await order_repo.update_status(order_uid, "completed")
        await referral_service.award_bonus_for_order(bot, user_id, amount_uzs)
        fallback = (
            f"{ce('check')} <b>{html.escape(method_label)} orqali hisobingiz to‘ldirildi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
        )
        await bot_send_rich_or_fallback(
            bot,
            target_chat_id,
            build_panel_rich_message(
                "Hisob to‘ldirildi",
                "check",
                kv=[
                    ("To‘lov usuli", method_label),
                    ("Buyurtma", order_uid),
                    ("Summa", f"{amount_uzs:,} so‘m"),
                ],
                paragraphs=["Balansingizga mablag‘ qo‘shildi."],
                footer=[rich_ce("sparkle"), " Keyingi xaridlaringizda ishlating"],
            ),
            fallback_html=fallback,
            reply_markup=main_menu_keyboard(text_service),
            message_effect_id=EFFECT_CELEBRATION,
        )
        return

    await user_repo.add_total_spent(user_id, float(amount_uzs))
    if order_type == "post_stars":
        fallback = (
            f"{ce('check')} <b>{html.escape(method_label)} orqali to‘lov qabul qilindi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} Postga stars yuborilmoqda..."
        )
        await bot_send_rich_or_fallback(
            bot,
            target_chat_id,
            build_panel_rich_message(
                "To‘lov qabul qilindi",
                "check",
                kv=[("To‘lov usuli", method_label), ("Buyurtma", order_uid)],
                paragraphs=["Postga stars yuborilmoqda..."],
                footer=[rich_ce("hourglass"), " Buyurtma bajarilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=main_menu_keyboard(text_service),
        )
        await order_service.execute_post_stars_order(bot, order)
        return

    if order_type in APILARIM_ORDER_TYPES:
        fallback = (
            f"{ce('check')} <b>{html.escape(method_label)} orqali to‘lov qabul qilindi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} NFT buyurtmasi bajarilmoqda..."
        )
        await bot_send_rich_or_fallback(
            bot,
            target_chat_id,
            build_panel_rich_message(
                "To‘lov qabul qilindi",
                "check",
                kv=[("To‘lov usuli", method_label), ("Buyurtma", order_uid)],
                paragraphs=["NFT buyurtmasi bajarilmoqda..."],
                footer=[rich_ce("hourglass"), " Buyurtma bajarilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=main_menu_keyboard(text_service),
        )
        await order_service.execute_apilarim_order(bot, order)
        return

    fallback = (
        f"{ce('check')} <b>{html.escape(method_label)} orqali to‘lov qabul qilindi!</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('hourglass')} Buyurtma bajarishga yuborildi."
    )
    await bot_send_rich_or_fallback(
        bot,
        target_chat_id,
        build_panel_rich_message(
            "To‘lov qabul qilindi",
            "check",
            kv=[("To‘lov usuli", method_label), ("Buyurtma", order_uid)],
            paragraphs=["Buyurtma bajarishga yuborildi."],
            footer=[rich_ce("hourglass"), " Natija tez orada keladi"],
        ),
        fallback_html=fallback,
        reply_markup=main_menu_keyboard(text_service),
        message_effect_id=EFFECT_CELEBRATION,
    )
    fulfillment_text = (
        f"{ce('target')} <b>Avto-to‘langan buyurtma ({html.escape(method_label)})</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('bag')} Turi: <b>{html.escape(order_type)}</b>\n"
        f"{ce('user')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
    )
    kb = manual_fulfillment_keyboard(order_uid)
    for aid in await admin_service.admin_ids():
        try:
            await safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
        except Exception:
            pass


@router.callback_query(F.data.startswith("pay_stars:"))
async def handle_pay_stars_cb(
    callback: CallbackQuery,
    bot: Bot,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "pending":
        await callback.answer("Buyurtma allaqachon ko‘rib chiqilgan.", show_alert=True)
        return

    rate = getStarsPrice(text_service)
    stars_amount = uzs_to_stars(int(order["amount_uzs"]), rate)
    await callback.answer()
    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=f"Buyurtma {order_uid}",
        description=f"{order['order_type']} | {int(order['amount_uzs']):,} so‘m",
        payload=f"order:{order_uid}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label="Telegram Stars", amount=stars_amount)],
    )


@router.pre_checkout_query()
async def handle_pre_checkout(
    query: PreCheckoutQuery, order_repo: OrderRepository
) -> None:
    payload = query.invoice_payload or ""
    if not payload.startswith("order:"):
        await query.answer(ok=False, error_message="Noto‘g‘ri to‘lov ma’lumoti.")
        return
    order_uid = payload.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or order["status"] != "pending":
        await query.answer(
            ok=False, error_message="Buyurtma topilmadi yoki allaqachon to‘langan."
        )
        return
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def handle_successful_stars_payment(
    message: Message,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    order_service: OrderService,
    referral_service: ReferralService,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    payment = message.successful_payment
    if not payment or not payment.invoice_payload.startswith("order:"):
        return
    order_uid = payment.invoice_payload.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order:
        return
    new_status = "completed" if order["order_type"] == "topup" else "processing"
    ok = await order_repo.mark_paid_external(
        order_uid,
        "telegram_stars",
        payment.telegram_payment_charge_id,
        new_status=new_status,
    )
    if not ok:
        return
    await state.clear()
    await _fulfill_paid_order(
        bot,
        config,
        order,
        order_repo,
        user_repo,
        order_service,
        referral_service,
        "Telegram Stars",
        message.chat.id,
        text_service,
        admin_service,
    )


@router.callback_query(F.data.startswith("pay_ton:"))
async def handle_pay_ton_cb(
    callback: CallbackQuery,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "pending":
        await callback.answer("Buyurtma allaqachon ko‘rib chiqilgan.", show_alert=True)
        return
    wallet = _get_ton_wallet(text_service)
    if not wallet:
        await callback.answer("TON hamyoni sozlanmagan.", show_alert=True)
        return

    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    amount_nano = uzs_to_nano_ton(int(order["amount_uzs"]), ton_rate)
    ton_url = build_ton_transfer_link(wallet, amount_nano, order_uid)
    text = (
        f"{ce('diamond')} <b>TON (Gram) Avtoto‘lov</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('coin')} Summa: <b>{format_ton(amount_nano)} TON</b> "
        f"(<i>{int(order['amount_uzs']):,} so‘m</i>)\n"
        f"{ce('lock')} Hamyon: <code>{html.escape(wallet)}</code>\n"
        f"{ce('memo')} Izoh (Comment): <code>{html.escape(order_uid)}</code>\n\n"
        "1. Pastdagi <b>TON Hamyonda to‘lash</b> tugmasini bosing (yoki izohga buyurtma kodini yozib o‘tkazing).\n"
        "2. O‘tkazmadan so‘ng <b>To‘lovni avto-tekshirish</b> tugmasini bosing."
    )
    if callback.message:
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "TON (Gram) Avtoto‘lov",
                "diamond",
                kv=[
                    ("Buyurtma", order_uid),
                    ("Summa", f"{format_ton(amount_nano)} TON ({int(order['amount_uzs']):,} so‘m)"),
                    ("Hamyon", wallet),
                    ("Izoh", order_uid),
                ],
                paragraphs=[
                    "1. TON Hamyonda to‘lash tugmasini bosing (yoki izohga buyurtma kodini yozib o‘tkazing).",
                    "2. O‘tkazmadan so‘ng To‘lovni avto-tekshirish tugmasini bosing.",
                ],
                footer=[rich_ce("lock"), " Izoh maydoniga buyurtma kodini yozing"],
            ),
            fallback_html=text,
            reply_markup=ton_payment_keyboard(order_uid, ton_url),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("verify_ton:"))
async def handle_verify_ton_cb(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    order_service: OrderService,
    referral_service: ReferralService,
    text_service: TextService,
    ton_service: TonService,
    admin_service: AdminService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "pending":
        await callback.answer("Buyurtma allaqachon tasdiqlangan!", show_alert=True)
        return
    wallet = _get_ton_wallet(text_service)
    if not wallet:
        await callback.answer("TON hamyoni sozlanmagan.", show_alert=True)
        return

    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    amount_nano = uzs_to_nano_ton(int(order["amount_uzs"]), ton_rate)
    tx_hash = await ton_service.find_matching_payment(wallet, amount_nano, order_uid)
    if not tx_hash:
        await callback.answer(
            "Tranzaksiya hali tarmoqda topilmadi. 10–20 soniyadan keyin qayta bosing.",
            show_alert=True,
        )
        return

    new_status = "completed" if order["order_type"] == "topup" else "processing"
    ok = await order_repo.mark_paid_external(
        order_uid, "ton", tx_hash, new_status=new_status
    )
    if not ok:
        await callback.answer("Ushbu tranzaksiya allaqachon ishlatilgan.", show_alert=True)
        return

    await state.clear()
    if callback.message:
        fallback = (
            f"{ce('check')} <b>TON to‘lovi tasdiqlandi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('memo')} TX: <code>{html.escape(tx_hash[:24])}...</code>"
        )
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "TON to‘lovi tasdiqlandi",
                "check",
                kv=[("Buyurtma", order_uid), ("TX", f"{tx_hash[:24]}...")],
                paragraphs=["To‘lov blockchain orqali tasdiqlandi."],
                footer=[rich_ce("sparkle"), " Buyurtma bajarilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=None,
        )
    await callback.answer("To‘lov tasdiqlandi!")
    await _fulfill_paid_order(
        bot,
        config,
        order,
        order_repo,
        user_repo,
        order_service,
        referral_service,
        "TON (Gram)",
        callback.from_user.id,
        text_service,
        admin_service,
    )


@router.callback_query(F.data.startswith("back_invoice:"))
async def handle_back_invoice_cb(
    callback: CallbackQuery,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    user = await user_repo.get_by_id(callback.from_user.id)
    amount_uzs = int(order["amount_uzs"])
    show_balance = bool(
        user and float(user["balance"]) >= amount_uzs and order["order_type"] != "topup"
    )
    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")
    stars_amount = uzs_to_stars(
        amount_uzs, getStarsPrice(text_service)
    )
    show_ton = bool(_get_ton_wallet(text_service))
    invoice = text_service.get_text(
        "payment_invoice",
        order_uid=order_uid,
        item_title=str(order["order_type"]),
        target=str(order["target"]),
        amount=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    if callback.message:
        await safe_edit_text(
            callback.message,
            invoice,
            reply_markup=payment_keyboard(
                order_uid,
                card_number,
                show_balance,
                stars_amount=stars_amount,
                show_ton_btn=show_ton,
            ),
        )
    await callback.answer()
