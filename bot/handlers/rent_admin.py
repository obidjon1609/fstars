import asyncio
import html
from sqlite3 import IntegrityError

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    rent_admin_item_keyboard,
    rent_admin_items_keyboard,
    rent_admin_menu_keyboard,
    rent_installation_keyboard,
    rent_payment_review_keyboard,
    rent_removal_keyboard,
)
from bot.keyboards.reply import ADMIN_BTN_RENT, admin_menu_keyboard, cancel_keyboard
from bot.states import AdminState
from bot.ui.custom_emojis import ce
from bot.ui.telegram_ui import safe_answer, safe_edit_text, safe_send_message
from database.repositories import AuditRepository, NftRentRepository
from services.gifter_service import GifterService, extract_error_code
from services.rent_utils import format_ton, is_valid_ton_address, parse_ton_amount
from services.text_service import TextService


router = Router()


async def _render_items(
    message: Message | CallbackQuery, rent_repo: NftRentRepository
) -> None:
    items = await rent_repo.get_nfts(active_only=False)
    text = (
        f"{ce('diamond')} <b>NFT ijarasi: inventar</b>\n\n"
        "NFT’ni tanlab, ijaraga berishni yoqing yoki yoping."
    )
    keyboard = rent_admin_items_keyboard(items)
    if isinstance(message, CallbackQuery):
        await safe_edit_text(message.message, text, reply_markup=keyboard)
    else:
        await safe_answer(message, text, reply_markup=keyboard)


@router.message(F.text == ADMIN_BTN_RENT, IsAdminFilter())
async def open_rent_admin(
    message: Message,
    state: FSMContext,
    text_service: TextService,
) -> None:
    await state.clear()
    wallet = text_service.get_setting("rent_ton_wallet")
    wallet_status = "o‘rnatilgan" if wallet else "o‘rnatilmagan"
    await safe_answer(
        message,
        f"{ce('diamond')} <b>NFT ijarasi boshqaruvi</b>\n\n"
        f"{ce('lock')} TON hamyoni: <b>{wallet_status}</b>\n"
        "Hamyonga admin sozlamalaridan manzil kiriting.",
        reply_markup=rent_admin_menu_keyboard(),
    )


@router.callback_query(F.data == "rentadmin_back", IsAdminFilter())
async def rent_admin_back_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    wallet_status = (
        "o‘rnatilgan"
        if text_service.get_setting("rent_ton_wallet")
        else "o‘rnatilmagan"
    )
    await safe_edit_text(
        callback.message,
        f"{ce('diamond')} <b>NFT ijarasi boshqaruvi</b>\n\n"
        f"{ce('lock')} TON hamyoni: <b>{wallet_status}</b>",
        reply_markup=rent_admin_menu_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "rentadmin_list", IsAdminFilter())
async def rent_admin_list_cb(
    callback: CallbackQuery, rent_repo: NftRentRepository
) -> None:
    await _render_items(callback, rent_repo)
    await callback.answer()


@router.callback_query(F.data == "rentadmin_sync_api", IsAdminFilter())
async def rent_admin_sync_api_cb(
    callback: CallbackQuery,
    gifter_service: GifterService,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    resp = await gifter_service.get_rental_nfts()
    if not resp.get("ok"):
        err_code = extract_error_code(resp.get("error"))
        if err_code == "nft_rent_not_supported":
            await safe_answer(
                callback.message,
                f"{ce('warning')} <b>API serverda NFT rent endpointi topilmadi.</b>\n\n"
                "Joriy <code>GIFTER_API_URL</code> faqat <b>Post Stars</b> va <b>Giftlar</b> API sini qo‘llab-quvvatlaydi. "
                "NFT’larni <b>NFT qo‘shish</b> tugmasi orqali qo‘shing.",
            )
            await callback.answer("API da NFT rent yo‘q", show_alert=True)
            return
        await callback.answer(f"API xatosi: {err_code}", show_alert=True)
        return

    result = resp.get("result") or {}
    raw_items = result.get("nfts") if isinstance(result, dict) else result
    if not isinstance(raw_items, list):
        await callback.answer("API javobi noto‘g‘ri formatda.", show_alert=True)
        return

    added = 0
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()[:80]
        address = str(item.get("nft_address") or item.get("address") or "").strip()
        price_raw = item.get("daily_price_nano") or parse_ton_amount(
            str(item.get("daily_price_ton") or item.get("price_ton") or "")
        )
        if not title or not is_valid_ton_address(address) or not price_raw:
            continue
        try:
            await rent_repo.create_nft(title, address, int(price_raw))
            added += 1
        except IntegrityError:
            continue

    await audit_repo.log(callback.from_user.id, "sync_rent_nfts_api", f"added={added}")
    await callback.answer(f"{added} ta yangi NFT yuklandi!", show_alert=True)
    await _render_items(callback, rent_repo)


@router.callback_query(F.data == "rentadmin_orders", IsAdminFilter())
async def rent_admin_orders_cb(
    callback: CallbackQuery,
    bot: Bot,
    rent_repo: NftRentRepository,
) -> None:
    rentals = await rent_repo.get_pending_rentals()
    await safe_edit_text(
        callback.message,
        f"{ce('memo')} <b>Ochiq NFT ijara buyurtmalari</b>\n\n"
        "Har bir buyurtma uchun amal quyida ko‘rsatilgan.",
        reply_markup=rent_admin_menu_keyboard(),
    )
    await callback.answer()
    if not rentals:
        await safe_answer(callback.message, f"{ce('check')} Ochiq ijara buyurtmalari yo‘q.")
        return

    for rental in rentals:
        status_text = {
            "awaiting_payment": "To‘lov hashini kutmoqda",
            "awaiting_review": "TON tranzaksiyasini tekshiring",
            "awaiting_account_link": "Foydalanuvchidan tc:// havola kutilmoqda",
            "install_pending": "Fragment’da NFT o‘rnatilishini yakunlang",
            "removal_pending": "NFT’ni Fragment’dan olib tashlang",
        }.get(rental["status"], rental["status"])
        text = (
            f"{ce('diamond')} <b>{html.escape(rental['nft_title'])}</b>\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
            f"{ce('user')} Foydalanuvchi: <code>{rental['user_id']}</code>\n"
            f"{ce('hourglass')} Holat: <b>{status_text}</b>\n"
            f"{ce('target')} Manzil: <code>{html.escape(rental['nft_address'])}</code>"
        )
        keyboard = None
        if rental["status"] == "awaiting_review":
            text += (
                f"\n{ce('coin')} Summa: <b>{format_ton(rental['amount_nano'])} TON</b>"
                f"\n{ce('lock')} Wallet: <code>{html.escape(rental['wallet_address'])}</code>"
                f"\n{ce('memo')} TX: <code>{html.escape(rental['payment_tx'] or '')}</code>"
            )
            keyboard = rent_payment_review_keyboard(int(rental["id"]))
        elif rental["status"] == "install_pending":
            text += (
                f"\n{ce('key')} Account link: <code>{html.escape(rental['account_link'] or '')}</code>"
                f"\n{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>"
            )
            keyboard = rent_installation_keyboard(int(rental["id"]))
        elif rental["status"] == "removal_pending":
            text += f"\n{ce('key')} Account link: <code>{html.escape(rental['account_link'] or '')}</code>"
            keyboard = rent_removal_keyboard(int(rental["id"]))
        await safe_send_message(bot, callback.from_user.id, text, reply_markup=keyboard)
        await asyncio.sleep(0.05)


@router.callback_query(F.data.startswith("rentadmin_item:"), IsAdminFilter())
async def rent_admin_item_cb(
    callback: CallbackQuery, rent_repo: NftRentRepository
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    item = await rent_repo.get_nft(int(raw_id))
    if not item:
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    status = f"{ce('check')} Faol" if item["is_active"] else f"{ce('cross')} Yopiq"
    await safe_edit_text(
        callback.message,
        f"{ce('diamond')} <b>{html.escape(item['title'])}</b>\n"
        f"{ce('target')} NFT manzili: <code>{html.escape(item['nft_address'])}</code>\n"
        f"{ce('coin')} Kunlik ijara: <b>{format_ton(item['daily_price_nano'])} TON</b>\n"
        f"{ce('sparkle')} Holat: <b>{status}</b>",
        reply_markup=rent_admin_item_keyboard(
            int(item["id"]), int(item["is_active"])
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("rentadmin_toggle:"), IsAdminFilter())
async def rent_admin_toggle_cb(
    callback: CallbackQuery,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    nft_id = int(raw_id)
    status = await rent_repo.toggle_nft(nft_id)
    if status is None:
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    await audit_repo.log(callback.from_user.id, "toggle_rent_nft", f"{nft_id}:{status}")
    await rent_admin_item_cb(callback, rent_repo)


@router.callback_query(F.data.startswith("rentadmin_price:"), IsAdminFilter())
async def rent_admin_price_cb(
    callback: CallbackQuery,
    state: FSMContext,
    rent_repo: NftRentRepository,
    text_service: TextService,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit() or not await rent_repo.get_nft(int(raw_id)):
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    await state.update_data(rent_nft_id=int(raw_id))
    await state.set_state(AdminState.rent_edit_price)
    await safe_answer(
        callback.message,
        f"{ce('coin')} Yangi kunlik ijara narxini TON’da kiriting:",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.rent_edit_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def rent_admin_save_price(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    price_nano = parse_ton_amount(message.text)
    if price_nano is None:
        await safe_answer(
            message,
            f"{ce('warning')} 9 kasrgacha aniqlikdagi musbat TON miqdorini kiriting.",
        )
        return
    data = await state.get_data()
    nft_id = int(data["rent_nft_id"])
    if not await rent_repo.update_nft_price(nft_id, price_nano):
        await safe_answer(
            message,
            f"{ce('warning')} NFT topilmadi.",
            reply_markup=admin_menu_keyboard(),
        )
        await state.clear()
        return
    await audit_repo.log(
        message.from_user.id,
        "update_rent_nft_price",
        f"{nft_id}:{price_nano}",
    )
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} Kunlik ijara narxi <b>{format_ton(price_nano)} TON</b> qilib yangilandi.",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data == "rentadmin_add", IsAdminFilter())
async def rent_admin_add_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.rent_add_title)
    await safe_answer(
        callback.message,
        f"{ce('diamond')} NFT nomini kiriting (ko‘pi bilan 80 belgi):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.rent_add_title, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def rent_admin_add_title(
    message: Message, state: FSMContext
) -> None:
    title = message.text.strip()
    if not title or len(title) > 80:
        await safe_answer(message, f"{ce('warning')} NFT nomi 1–80 belgi bo‘lishi kerak.")
        return
    await state.update_data(rent_nft_title=title)
    await state.set_state(AdminState.rent_add_address)
    await safe_answer(message, f"{ce('lock')} NFT saqlanayotgan TON manzilini yuboring:")


@router.message(AdminState.rent_add_address, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def rent_admin_add_address(
    message: Message, state: FSMContext
) -> None:
    address = message.text.strip()
    if not is_valid_ton_address(address):
        await safe_answer(
            message, f"{ce('warning')} TON friendly yoki raw manzilini to‘g‘ri kiriting."
        )
        return
    await state.update_data(rent_nft_address=address)
    await state.set_state(AdminState.rent_add_price)
    await safe_answer(
        message, f"{ce('coin')} Kunlik ijara narxini TON’da kiriting (masalan, 0.5):"
    )


@router.message(AdminState.rent_add_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def rent_admin_add_price(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    price_nano = parse_ton_amount(message.text)
    if price_nano is None:
        await safe_answer(
            message,
            f"{ce('warning')} 9 kasrgacha aniqlikdagi musbat TON miqdorini kiriting.",
        )
        return

    data = await state.get_data()
    try:
        nft_id = await rent_repo.create_nft(
            data["rent_nft_title"], data["rent_nft_address"], price_nano
        )
    except IntegrityError:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} Bu TON manzili inventarda bor. Boshqa manzil kiriting yoki ro‘yxatdagi NFT’ni yoqing.",
            reply_markup=admin_menu_keyboard(),
        )
        return

    await audit_repo.log(message.from_user.id, "add_rent_nft", str(nft_id))
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} <b>{html.escape(data['rent_nft_title'])}</b> ijaraga qo‘shildi "
        f"(<b>{format_ton(price_nano)} TON/kun</b>).",
        reply_markup=admin_menu_keyboard(),
    )
