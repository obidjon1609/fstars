import html
from sqlite3 import IntegrityError

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.filters import DynamicButtonFilter, IsAdminFilter
from bot.keyboards.inline import (
    rent_admin_item_keyboard,
    rent_admin_items_keyboard,
    rent_admin_menu_keyboard,
    rent_installation_keyboard,
    rent_payment_review_keyboard,
    rent_removal_keyboard,
)
from bot.states import AdminState
from database.repositories import AuditRepository, NftRentRepository
from services.rent_utils import format_ton, is_valid_ton_address, parse_ton_amount
from services.text_service import TextService


router = Router()


@router.message(DynamicButtonFilter("btn_cancel"), IsAdminFilter())
async def cancel_rent_admin_input(
    message: Message, state: FSMContext
) -> None:
    await state.clear()
    await message.answer("NFT boshqaruvi bekor qilindi.")


async def _render_items(
    message: Message | CallbackQuery, rent_repo: NftRentRepository
) -> None:
    items = await rent_repo.get_nfts(active_only=False)
    text = "💠 <b>NFT ijarasi: inventar</b>\n\nNFT’ni tanlab, ijaraga berishni yoqing yoki yoping."
    keyboard = rent_admin_items_keyboard(items)
    if isinstance(message, CallbackQuery):
        await message.message.edit_text(text, reply_markup=keyboard)
    else:
        await message.answer(text, reply_markup=keyboard)


@router.message(F.text == "💠 NFT ijarasi", IsAdminFilter())
async def open_rent_admin(
    message: Message,
    state: FSMContext,
    text_service: TextService,
) -> None:
    await state.clear()
    wallet = text_service.get_setting("rent_ton_wallet")
    wallet_status = "o‘rnatilgan" if wallet else "o‘rnatilmagan"
    await message.answer(
        f"💠 <b>NFT ijarasi boshqaruvi</b>\n\nTON hamyoni: <b>{wallet_status}</b>\n"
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
    await callback.message.edit_text(
        f"💠 <b>NFT ijarasi boshqaruvi</b>\n\nTON hamyoni: <b>{wallet_status}</b>",
        reply_markup=rent_admin_menu_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "rentadmin_list", IsAdminFilter())
async def rent_admin_list_cb(
    callback: CallbackQuery, rent_repo: NftRentRepository
) -> None:
    await _render_items(callback, rent_repo)
    await callback.answer()


@router.callback_query(F.data == "rentadmin_orders", IsAdminFilter())
async def rent_admin_orders_cb(
    callback: CallbackQuery,
    bot: Bot,
    rent_repo: NftRentRepository,
) -> None:
    rentals = await rent_repo.get_pending_rentals()
    await callback.message.edit_text(
        "🧾 <b>Ochiq NFT ijara buyurtmalari</b>\n\n"
        "Har bir buyurtma uchun amal quyida ko‘rsatilgan.",
        reply_markup=rent_admin_menu_keyboard(),
    )
    await callback.answer()
    if not rentals:
        await callback.message.answer("Ochiq ijara buyurtmalari yo‘q.")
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
            f"💠 <b>{html.escape(rental['nft_title'])}</b>\n"
            f"Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
            f"Foydalanuvchi: <code>{rental['user_id']}</code>\n"
            f"Holat: <b>{status_text}</b>\n"
            f"Manzil: <code>{html.escape(rental['nft_address'])}</code>"
        )
        keyboard = None
        if rental["status"] == "awaiting_review":
            text += (
                f"\nSumma: <b>{format_ton(rental['amount_nano'])} TON</b>"
                f"\nWallet: <code>{html.escape(rental['wallet_address'])}</code>"
                f"\nTX: <code>{html.escape(rental['payment_tx'] or '')}</code>"
            )
            keyboard = rent_payment_review_keyboard(int(rental["id"]))
        elif rental["status"] == "install_pending":
            text += (
                f"\nAccount link: <code>{html.escape(rental['account_link'] or '')}</code>"
                f"\nMuddat: <b>{rental['duration_days']} kun</b>"
            )
            keyboard = rent_installation_keyboard(int(rental["id"]))
        elif rental["status"] == "removal_pending":
            text += f"\nAccount link: <code>{html.escape(rental['account_link'] or '')}</code>"
            keyboard = rent_removal_keyboard(int(rental["id"]))
        await bot.send_message(callback.from_user.id, text, reply_markup=keyboard)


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
    status = "Faol" if item["is_active"] else "Yopiq"
    await callback.message.edit_text(
        f"💠 <b>{html.escape(item['title'])}</b>\n"
        f"📍 NFT manzili: <code>{html.escape(item['nft_address'])}</code>\n"
        f"💰 Kunlik ijara: <b>{format_ton(item['daily_price_nano'])} TON</b>\n"
        f"⚙️ Holat: <b>{status}</b>",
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
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit() or not await rent_repo.get_nft(int(raw_id)):
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    await state.update_data(rent_nft_id=int(raw_id))
    await state.set_state(AdminState.rent_edit_price)
    await callback.message.answer("Yangi kunlik ijara narxini TON’da kiriting:")
    await callback.answer()


@router.message(AdminState.rent_edit_price, F.text, IsAdminFilter())
async def rent_admin_save_price(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    price_nano = parse_ton_amount(message.text)
    if price_nano is None:
        await message.answer("⚠️ 9 kasrgacha aniqlikdagi musbat TON miqdorini kiriting.")
        return
    data = await state.get_data()
    nft_id = int(data["rent_nft_id"])
    if not await rent_repo.update_nft_price(nft_id, price_nano):
        await message.answer("NFT topilmadi.")
        await state.clear()
        return
    await audit_repo.log(
        message.from_user.id,
        "update_rent_nft_price",
        f"{nft_id}:{price_nano}",
    )
    await state.clear()
    await message.answer(
        f"✅ Kunlik ijara narxi {format_ton(price_nano)} TON qilib yangilandi.",
        reply_markup=rent_admin_menu_keyboard(),
    )


@router.callback_query(F.data == "rentadmin_add", IsAdminFilter())
async def rent_admin_add_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminState.rent_add_title)
    await callback.message.answer("NFT nomini kiriting (ko‘pi bilan 80 belgi):")
    await callback.answer()


@router.message(AdminState.rent_add_title, F.text, IsAdminFilter())
async def rent_admin_add_title(
    message: Message, state: FSMContext
) -> None:
    title = message.text.strip()
    if not title or len(title) > 80:
        await message.answer("⚠️ NFT nomi 1–80 belgi bo‘lishi kerak.")
        return
    await state.update_data(rent_nft_title=title)
    await state.set_state(AdminState.rent_add_address)
    await message.answer("NFT saqlanayotgan TON manzilini yuboring:")


@router.message(AdminState.rent_add_address, F.text, IsAdminFilter())
async def rent_admin_add_address(
    message: Message, state: FSMContext
) -> None:
    address = message.text.strip()
    if not is_valid_ton_address(address):
        await message.answer("⚠️ TON friendly yoki raw manzilini to‘g‘ri kiriting.")
        return
    await state.update_data(rent_nft_address=address)
    await state.set_state(AdminState.rent_add_price)
    await message.answer("Kunlik ijara narxini TON’da kiriting (masalan, 0.5):")


@router.message(AdminState.rent_add_price, F.text, IsAdminFilter())
async def rent_admin_add_price(
    message: Message,
    state: FSMContext,
    rent_repo: NftRentRepository,
    audit_repo: AuditRepository,
) -> None:
    price_nano = parse_ton_amount(message.text)
    if price_nano is None:
        await message.answer("⚠️ 9 kasrgacha aniqlikdagi musbat TON miqdorini kiriting.")
        return

    data = await state.get_data()
    try:
        nft_id = await rent_repo.create_nft(
            data["rent_nft_title"], data["rent_nft_address"], price_nano
        )
    except IntegrityError:
        await state.clear()
        await message.answer(
            "⚠️ Bu TON manzili inventarda bor. Boshqa manzil kiriting yoki ro‘yxatdagi NFT’ni yoqing."
        )
        return

    await audit_repo.log(message.from_user.id, "add_rent_nft", str(nft_id))
    await state.clear()
    await message.answer(
        f"✅ <b>{html.escape(data['rent_nft_title'])}</b> ijaraga qo‘shildi "
        f"({format_ton(price_nano)} TON/kun).",
        reply_markup=rent_admin_menu_keyboard(),
    )
