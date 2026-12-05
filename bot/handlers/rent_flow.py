import html
import logging
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
import json
from bot.filters import DynamicButtonFilter, IsAdminFilter
from bot.keyboards.inline import (
    fragment_catalog_keyboard,
    nft_rent_catalog_keyboard,
    rent_installation_keyboard,
    rent_payment_keyboard,
    rent_payment_review_keyboard,
)
from bot.keyboards.reply import cancel_keyboard, main_menu_keyboard
from bot.states import NftRentState
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce
from bot.ui.telegram_ui import safe_answer, safe_edit_reply_markup, safe_edit_text, safe_send_message
from config import Config
from database.repositories import AuditRepository, NftRentRepository
from services.fragment_service import FragmentService
from services.order_service import OrderService
from services.rent_utils import (
    MAX_NANO_TON,
    format_ton,
    is_valid_tc_link,
    is_valid_tx_reference,
)
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()


def _admin_ids(config: Config) -> tuple[int, ...]:
    if config.admin_ids:
        return config.admin_ids
    return (config.primary_admin_id,) if config.primary_admin_id else ()


async def _ask_for_payment_tx(message: Message, rental: dict[str, Any]) -> None:
    await safe_answer(
        message,
        f"{ce('diamond')} <b>NFT ijarasi uchun to‘lov</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
        f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
        f"{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>\n"
        f"{ce('coin')} To‘lov: <b>{format_ton(rental['amount_nano'])} TON</b>\n"
        f"{ce('lock')} TON hamyon: <code>{html.escape(rental['wallet_address'])}</code>\n\n"
        "TON’ni yuqoridagi hamyonga yuboring, so‘ng tranzaksiya hashini yoki "
        "tonscan.org / tonviewer.com havolasini yuboring. To‘lov admin tomonidan "
        "zanjirda tekshirilmaguncha tasdiqlanmaydi.",
        reply_markup=rent_payment_keyboard(int(rental["id"])),
    )


async def _notify_admins_payment(
    bot: Bot, config: Config, rental: dict[str, Any]
) -> None:
    text = (
        f"{ce('diamond')} <b>NFT ijara to‘lovi tekshiruvi</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
        f"{ce('user')} Foydalanuvchi: <code>{rental['user_id']}</code>\n"
        f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
        f"{ce('target')} NFT manzili: <code>{html.escape(rental['nft_address'])}</code>\n"
        f"{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>\n"
        f"{ce('coin')} Summa: <b>{format_ton(rental['amount_nano'])} TON</b>\n"
        f"{ce('lock')} Qabul qiluvchi hamyon: <code>{html.escape(rental['wallet_address'])}</code>\n"
        f"{ce('memo')} Tranzaksiya: <code>{html.escape(rental['payment_tx'] or '')}</code>\n\n"
        "TON explorer’da manzil, summa va tasdiqlarni tekshiring."
    )
    for admin_id in _admin_ids(config):
        try:
            await safe_send_message(
                bot,
                admin_id,
                text,
                reply_markup=rent_payment_review_keyboard(int(rental["id"])),
            )
        except Exception as exc:
            logger.warning(
                "Could not notify admin %s about NFT rental %s: %s",
                admin_id,
                rental["rental_uid"],
                exc,
            )


async def _handle_payment_tx(
    message: Message,
    rental: dict[str, Any],
    state: FSMContext,
    bot: Bot,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    tx = (message.text or "").strip()
    if not is_valid_tx_reference(tx):
        await safe_answer(
            message,
            f"{ce('warning')} Tranzaksiya hashini yoki tonviewer.com / tonscan.org havolasini yuboring.",
        )
        return
    submitted = await rent_repo.submit_payment_tx(
        int(rental["id"]), message.from_user.id, tx
    )
    if not submitted:
        await safe_answer(
            message,
            f"{ce('warning')} Bu tranzaksiya allaqachon ishlatilgan yoki buyurtma holati o‘zgargan.",
        )
        return
    await state.clear()
    updated = await rent_repo.get_rental(int(rental["id"]))
    if updated:
        await _notify_admins_payment(bot, config, updated)
    await safe_answer(
        message,
        f"{ce('check')} Tranzaksiya ma’lumoti qabul qilindi. Admin tekshirganidan keyin sizdan "
        "<code>tc://</code> account havolasi so‘raladi.",
        reply_markup=main_menu_keyboard(text_service),
    )


async def _handle_account_link(
    message: Message,
    rental: dict[str, Any],
    state: FSMContext,
    bot: Bot,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    account_link = (message.text or "").strip()
    if not is_valid_tc_link(account_link):
        await safe_answer(
            message,
            f"{ce('warning')} <code>tc://</code> bilan boshlanadigan account havolasini yuboring. "
            "Hech qachon parol, SMS-kod yoki seed phrase yubormang.",
        )
        return
    submitted = await rent_repo.submit_account_link(
        int(rental["id"]), message.from_user.id, account_link
    )
    if not submitted:
        await safe_answer(
            message, f"{ce('warning')} Ijara holati o‘zgargan. Admin bilan bog‘laning."
        )
        return

    await state.clear()
    updated = await rent_repo.get_rental(int(rental["id"]))
    if updated:
        admin_text = (
            f"{ce('diamond')} <b>NFT’ni Fragment’da o‘rnatish</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(updated['rental_uid'])}</code>\n"
            f"{ce('user')} Foydalanuvchi: <code>{updated['user_id']}</code>\n"
            f"{ce('diamond')} NFT: <b>{html.escape(updated['nft_title'])}</b>\n"
            f"{ce('target')} NFT manzili: <code>{html.escape(updated['nft_address'])}</code>\n"
            f"{ce('key')} Account havolasi: <code>{html.escape(account_link)}</code>\n"
            f"{ce('calendar')} Muddat: <b>{updated['duration_days']} kun</b>"
        )
        for admin_id in _admin_ids(config):
            try:
                await safe_send_message(
                    bot,
                    admin_id,
                    admin_text,
                    reply_markup=rent_installation_keyboard(
                        int(updated["id"]), account_link=account_link
                    ),
                )
            except Exception as exc:
                logger.warning(
                    "Could not send installation task to admin %s: %s",
                    admin_id,
                    exc,
                )
    await safe_answer(
        message,
        f"{ce('check')} Account havolasi adminlarga yuborildi. NFT Fragment orqali o‘rnatilib, "
        "admin ijarani faollashtirgach muddat boshlanadi.",
        reply_markup=main_menu_keyboard(text_service),
    )


@router.callback_query(F.data.startswith("rent_cancel:"))
async def cancel_unpaid_rental(
    callback: CallbackQuery,
    state: FSMContext,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    cancelled = await rent_repo.cancel_unpaid_rental(
        int(raw_id), callback.from_user.id
    )
    if not cancelled:
        await callback.answer(
            "Buyurtmani bekor qilib bo‘lmaydi. To‘lov yuborgan bo‘lsangiz, "
            "admin bilan bog‘laning.",
            show_alert=True,
        )
        return
    await state.clear()
    await safe_edit_reply_markup(callback.message, reply_markup=None)
    await callback.answer("Ijara buyurtmasi bekor qilindi.")
    await safe_answer(
        callback.message,
        f"{ce('cross')} Ijara buyurtmasi bekor qilindi.",
        reply_markup=main_menu_keyboard(text_service),
    )


class RentalInputFilter(BaseFilter):
    async def __call__(self, message: Message, rent_repo: NftRentRepository) -> bool:
        if not message.from_user or not message.text or message.text.startswith("/"):
            return False
        rental = await rent_repo.get_user_pending_rental(message.from_user.id)
        if not rental:
            return False
        if rental["status"] == "awaiting_payment" and is_valid_tx_reference(
            message.text.strip()
        ):
            return True
        return (
            rental["status"] == "awaiting_account_link"
            and message.text.strip().startswith("tc://")
        )


@router.message(DynamicButtonFilter("btn_nft_rent"))
async def open_nft_rent(
    message: Message,
    state: FSMContext,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    await state.clear()
    pending = await rent_repo.get_user_pending_rental(message.from_user.id)
    if pending:
        if pending["status"] == "awaiting_payment":
            await state.set_state(NftRentState.waiting_for_payment_tx)
            await _ask_for_payment_tx(message, pending)
        elif pending["status"] == "awaiting_account_link":
            await state.set_state(NftRentState.waiting_for_account_link)
            await safe_answer(
                message,
                f"{ce('check')} To‘lov tasdiqlandi. <code>tc://</code> bilan boshlanadigan account havolangizni "
                "yuboring. Parol yoki SMS-kod yubormang.",
            )
        else:
            status_text = (
                "Ijara muddati tugagan, NFT account’dan olib tashlanmoqda."
                if pending["status"] == "removal_pending"
                else "Buyurtmangiz admin tekshiruvida yoki Fragment’da o‘rnatilmoqda."
            )
            await safe_answer(
                message,
                f"{ce('hourglass')} <code>{html.escape(pending['rental_uid'])}</code> — {status_text}",
            )
        return

    items = await rent_repo.get_nfts()
    display_items = [
        {**item, "daily_price": f"{format_ton(item['daily_price_nano'])} TON/kun"}
        for item in items
    ]
    intro = (
        f"{ce('diamond')} <b>NFT ijarasi</b>\n\nIjaraga olmoqchi bo‘lgan NFT’ni tanlang:"
        if items
        else f"{ce('diamond')} <b>NFT ijarasi va Fragment katalogi</b>\n\n"
        "Hozircha bot inventarida bo‘sh NFT yo‘q, lekin Fragment’dagi sotuvdagi NFT’larni ko‘rishingiz mumkin:"
    )
    await safe_answer(
        message,
        intro,
        reply_markup=nft_rent_catalog_keyboard(display_items, config.webapp_url),
    )


async def _render_fragment_catalog_text(
    fragment_service: FragmentService, category: str
) -> str:
    data = await fragment_service.query_items(category=category, limit=12, offset=0)
    counts = data["counts"]
    cat_titles = {
        "all": "Barcha kategoriyalar",
        "gifts": "🎁 Collectible Giftlar",
        "usernames": "👤 Telegram Usernamelar",
        "numbers": "📱 Anonymous +888 Raqamlar",
    }
    lines = [
        f"{ce('diamond')} <b>Fragment Sotuvdagi NFTlar — {cat_titles.get(category, category)}</b>\n",
        f"{ce('gift')} Giftlar: <b>{counts['gifts']}</b> | "
        f"{ce('user')} Usernamelar: <b>{counts['usernames']}</b> | "
        f"{ce('phone')} +888: <b>{counts['numbers']}</b>\n",
    ]
    for item in data["items"][:10]:
        lines.append(
            f"• <a href=\"{html.escape(item['url'])}\">{html.escape(item['title'])}</a> — <b>{html.escape(item['price_label'])}</b>"
        )
    return "\n".join(lines)


@router.message(Command("fragment"))
async def cmd_fragment_catalog(
    message: Message,
    config: Config,
    fragment_service: FragmentService,
) -> None:
    text = await _render_fragment_catalog_text(fragment_service, "all")
    await safe_answer(
        message,
        text,
        reply_markup=fragment_catalog_keyboard(config.webapp_url),
        disable_web_page_preview=True,
    )


@router.callback_query(F.data.startswith("fragment_catalog:"))
async def cb_fragment_catalog(
    callback: CallbackQuery,
    config: Config,
    fragment_service: FragmentService,
) -> None:
    category = callback.data.split(":", 1)[1]
    text = await _render_fragment_catalog_text(fragment_service, category)
    if callback.message:
        await safe_edit_text(
            callback.message,
            text,
            reply_markup=fragment_catalog_keyboard(config.webapp_url),
            disable_web_page_preview=True,
        )
    await callback.answer()


@router.message(F.web_app_data)
async def handle_webapp_data(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    try:
        payload = json.loads(message.web_app_data.data)
    except Exception:
        return
    if payload.get("action") != "rent":
        return
    raw_id = str(payload.get("id", "")).replace("rent:", "")
    if not raw_id.isdigit():
        return
    nft = await rent_repo.get_nft(int(raw_id))
    if not nft or not nft["is_active"]:
        await safe_answer(message, f"{ce('warning')} Bu NFT hozir ijarada mavjud emas.")
        return
    if not text_service.get_setting("rent_ton_wallet"):
        await safe_answer(message, f"{ce('warning')} Ijara to‘lov hamyoni sozlanmagan.")
        return
    await state.update_data(rent_nft_id=int(raw_id))
    await state.set_state(NftRentState.waiting_for_duration)
    await safe_answer(
        message,
        f"{ce('diamond')} <b>{html.escape(nft['title'])}</b>\n"
        f"{ce('coin')} Kunlik narx: <b>{format_ton(nft['daily_price_nano'])} TON</b>\n\n"
        "Ijara muddatini kunlarda kiriting (1–365):",
        reply_markup=cancel_keyboard(text_service),
    )


@router.callback_query(F.data.startswith("rent_nft:"))
async def select_nft_for_rent(
    callback: CallbackQuery,
    state: FSMContext,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    pending = await rent_repo.get_user_pending_rental(callback.from_user.id)
    if pending:
        await callback.answer(
            "Sizda yakunlanmagan ijara buyurtmasi mavjud.", show_alert=True
        )
        return
    available_nfts = {int(item["id"]): item for item in await rent_repo.get_nfts()}
    nft = available_nfts.get(int(raw_id))
    if not nft:
        await callback.answer("Bu NFT hozir ijarada mavjud emas.", show_alert=True)
        return
    if not text_service.get_setting("rent_ton_wallet"):
        await callback.answer("Ijara to‘lov hamyoni sozlanmagan.", show_alert=True)
        return
    await state.update_data(rent_nft_id=int(raw_id))
    await state.set_state(NftRentState.waiting_for_duration)
    await safe_answer(
        callback.message,
        f"{ce('diamond')} <b>{html.escape(nft['title'])}</b>\n"
        f"{ce('coin')} Kunlik narx: <b>{format_ton(nft['daily_price_nano'])} TON</b>\n\n"
        "Ijara muddatini kunlarda kiriting (1–365):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(NftRentState.waiting_for_duration, F.text, ~F.text.startswith("/"))
async def process_rent_duration(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    raw_days = message.text.strip()
    if not raw_days.isdigit() or not 1 <= int(raw_days) <= 365:
        await safe_answer(
            message, f"{ce('warning')} Ijara muddati 1–365 kun oralig‘ida bo‘lishi kerak."
        )
        return
    data = await state.get_data()
    nft = await rent_repo.get_nft(int(data["rent_nft_id"]))
    wallet = text_service.get_setting("rent_ton_wallet")
    if not nft or not nft["is_active"] or not wallet:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} NFT yoki to‘lov hamyoni hozir mavjud emas.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    days = int(raw_days)
    amount_nano = int(nft["daily_price_nano"]) * days
    if amount_nano > MAX_NANO_TON:
        await safe_answer(
            message, f"{ce('warning')} Hisoblangan summa limitdan oshib ketdi."
        )
        return
    rental = await rent_repo.create_rental(
        rental_uid=OrderService.generate_order_uid(),
        user_id=message.from_user.id,
        nft_id=int(nft["id"]),
        duration_days=days,
        amount_nano=amount_nano,
        wallet_address=wallet,
    )
    if not rental:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} NFT boshqa foydalanuvchiga band yoki sizda yakunlanmagan ijara bor. "
            "To‘lovni yakunlang yoki admin tekshiruvini kuting.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return
    await state.clear()
    await state.set_state(NftRentState.waiting_for_payment_tx)
    await _ask_for_payment_tx(
        message, {**rental, "wallet_address": wallet}
    )


@router.message(
    NftRentState.waiting_for_payment_tx, F.text, ~F.text.startswith("/")
)
async def receive_rent_payment_tx(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    rental = await rent_repo.get_user_pending_rental(message.from_user.id)
    if not rental:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} Faol ijara buyurtmasi topilmadi.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return
    if rental["status"] == "awaiting_payment":
        await _handle_payment_tx(
            message, rental, state, bot, config, rent_repo, text_service
        )
    elif rental["status"] == "awaiting_account_link":
        await _handle_account_link(
            message, rental, state, bot, config, rent_repo, text_service
        )


@router.message(
    NftRentState.waiting_for_account_link, F.text, ~F.text.startswith("/")
)
async def receive_rent_account_link(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    rental = await rent_repo.get_user_pending_rental(message.from_user.id)
    if not rental:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} Faol ijara buyurtmasi topilmadi.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return
    if rental["status"] == "awaiting_account_link":
        await _handle_account_link(
            message, rental, state, bot, config, rent_repo, text_service
        )
    elif rental["status"] == "awaiting_payment":
        await _handle_payment_tx(
            message, rental, state, bot, config, rent_repo, text_service
        )


@router.message(RentalInputFilter(), F.text)
async def resume_rental_input_after_restart(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    rental = await rent_repo.get_user_pending_rental(message.from_user.id)
    if not rental:
        return
    if rental["status"] == "awaiting_payment":
        await _handle_payment_tx(
            message, rental, state, bot, config, rent_repo, text_service
        )
    elif rental["status"] == "awaiting_account_link":
        await _handle_account_link(
            message, rental, state, bot, config, rent_repo, text_service
        )


@router.callback_query(F.data.startswith("rent_payment_ok:"), IsAdminFilter())
async def approve_rent_payment(
    callback: CallbackQuery,
    bot: Bot,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit() or not await rent_repo.approve_payment(int(raw_id)):
        await callback.answer("To‘lov buyurtmasi allaqachon ko‘rib chiqilgan.", show_alert=True)
        return
    rental = await rent_repo.get_rental(int(raw_id))
    if not rental:
        await callback.answer("Ijara buyurtmasi topilmadi.", show_alert=True)
        return
    await audit_repo.log(callback.from_user.id, "verify_rent_payment", rental["rental_uid"])
    await safe_edit_reply_markup(callback.message, reply_markup=None)
    await callback.answer("To‘lov tasdiqlandi.")
    try:
        await safe_send_message(
            bot,
            int(rental["user_id"]),
            f"{ce('check')} To‘lov admin tomonidan tasdiqlandi. Endi <code>tc://</code> bilan boshlanadigan "
            "Telegram account havolangizni yuboring. Parol, SMS-kod yoki seed phrase "
            "yubormang.",
        )
    except Exception as exc:
        logger.warning("Could not notify rent user %s: %s", rental["user_id"], exc)


@router.callback_query(F.data.startswith("rent_activate:"), IsAdminFilter())
async def activate_rental(
    callback: CallbackQuery,
    bot: Bot,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit() or not await rent_repo.activate_rental(int(raw_id)):
        await callback.answer("Ijara allaqachon faollashtirilgan yoki holati noto‘g‘ri.", show_alert=True)
        return
    rental = await rent_repo.get_rental(int(raw_id))
    if not rental:
        await callback.answer("Ijara buyurtmasi topilmadi.", show_alert=True)
        return
    await audit_repo.log(callback.from_user.id, "activate_nft_rental", rental["rental_uid"])
    await safe_edit_reply_markup(callback.message, reply_markup=None)
    await callback.answer("Transfer admin tomonidan tekshirildi, ijara faollashtirildi.")
    try:
        await safe_send_message(
            bot,
            int(rental["user_id"]),
            f"{ce('party')} <b>NFT ijarangiz boshlandi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
            f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
            f"{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>\n"
            f"{ce('hourglass')} Tugash vaqti (UTC): <code>{rental['expires_at']}</code>\n\n"
            "NFT’ni Fragment orqali Telegram accountingizga o‘rnating. Ijara muddati "
            "tugaganda bot sizga xabar beradi.",
            message_effect_id=EFFECT_CELEBRATION,
        )
    except Exception as exc:
        logger.warning("Could not notify rent activation %s: %s", rental["user_id"], exc)


@router.callback_query(F.data.startswith("rent_remove_done:"), IsAdminFilter())
async def finish_rental_removal(
    callback: CallbackQuery,
    bot: Bot,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Ijara topilmadi.", show_alert=True)
        return
    rental_id = int(raw_id)
    if not await rent_repo.complete_rental_removal(rental_id):
        await callback.answer(
            "Ijara olib tashlash jarayonida emas yoki allaqachon yakunlangan.",
            show_alert=True,
        )
        return
    rental = await rent_repo.get_rental(rental_id)
    if not rental:
        await callback.answer("Ijara buyurtmasi topilmadi.", show_alert=True)
        return
    await audit_repo.log(
        callback.from_user.id, "complete_rent_removal", rental["rental_uid"]
    )
    await safe_edit_reply_markup(callback.message, reply_markup=None)
    await callback.answer("NFT inventarga qaytdi.")
    try:
        await safe_send_message(
            bot,
            int(rental["user_id"]),
            f"{ce('hourglass_done')} <b>NFT ijarasi yakunlandi</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
            f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
            "Keyingi ijara uchun bot katalogidan tanlashingiz mumkin.",
        )
    except Exception as exc:
        logger.warning("Could not notify rent removal %s: %s", rental["user_id"], exc)
