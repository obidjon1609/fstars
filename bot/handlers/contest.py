import html
import logging
import random
import re

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from bot.admin_ui import (
    delete_admin_input,
    get_admin_panel,
    render_admin_panel,
)
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_confirm_keyboard,
    admin_contest_detail_keyboard,
    admin_contest_keyboard,
    admin_contests_list_keyboard,
    admin_hub_keyboard,
    admin_input_keyboard,
)
from bot.keyboards.reply import ADMIN_BTN_CONTEST
from bot.states import AdminState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import bot_send_rich_or_fallback, build_panel_rich_message
from config import Config
from database.repositories import AuditRepository, ContestRepository


logger = logging.getLogger(__name__)
router = Router()

TME_PATTERN = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})/?$")


def _parse_channel_ref(raw: str) -> str | None:
    value = raw.strip()
    if not value:
        return None
    m = TME_PATTERN.match(value)
    if m:
        return f"@{m.group(1)}"
    if value.startswith("@"):
        return value
    if value.startswith("-") and value[1:].isdigit():
        return value
    if value.isdigit():
        return value
    if re.fullmatch(r"[A-Za-z0-9_]{4,}", value):
        return f"@{value}"
    return None


def _channel_chat_id(channel: str) -> str | int:
    if channel.lstrip("-").isdigit():
        return int(channel)
    return channel


def _contest_post_text(contest: dict) -> str:
    prize = contest.get("prize")
    prize_line = f"\n{ce('trophy')} Sovrin: <b>{html.escape(str(prize))}</b>" if prize else ""
    return (
        f"{ce('party')} <b>KONKURS!</b>{prize_line}\n\n"
        f"{html.escape(str(contest['text']))}\n\n"
        f"{ce('target')} Qatnashish uchun pastdagi tugmani bosing:"
    )


def _contest_join_keyboard(contest_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Qatnashish",
                    callback_data=f"contest_join:{contest_id}",
                    style="primary",
                )
            ]
        ]
    )


async def _show_admin_input(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None
) -> None:
    panel = get_admin_panel(message.from_user.id)
    await render_admin_panel(
        message.bot,
        message.from_user.id,
        text,
        reply_markup or admin_input_keyboard(),
        path=panel.path if panel else "contests",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.message(F.text.in_({ADMIN_BTN_CONTEST, "Konkurs"}), IsAdminFilter())
async def open_contest_admin(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await state.clear()
    await render_admin_panel(
        bot,
        message.from_user.id,
        f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:",
        admin_hub_keyboard(),
        path="menu",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.callback_query(F.data == "contest_admin:menu", IsAdminFilter())
async def contest_menu_cb(callback: CallbackQuery) -> None:
    if callback.message:
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('trophy')} <b>Konkurs boshqaruvi</b>\n\n"
            "Konkurs e'lon qiling, ishtirokchilarni kuzating va g'olibni tanlang.",
            admin_contest_keyboard(),
            path="contests",
            message=callback.message,
        )
    await callback.answer()


@router.callback_query(F.data == "contest_admin:new", IsAdminFilter())
async def contest_new_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminState.contest_waiting_text)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('memo')} <b>1/3 — Konkurs matni</b>\n\n"
        "Kanalga joylanadigan konkurs e'lon matnini yuboring "
        "(sovg'a shartlari, vaqti va h.k.):",
        admin_input_keyboard(),
        path="contests",
        message=callback.message,
    )
    await callback.answer()


@router.message(
    AdminState.contest_waiting_text, F.text, ~F.text.startswith("/"), IsAdminFilter()
)
async def contest_got_text(
    message: Message, state: FSMContext
) -> None:
    text = message.text.strip()
    if len(text) < 5 or len(text) > 4000:
        await _show_admin_input(
            message, f"{ce('warning')} Matn 5–4000 belgi orasida bo'lsin."
        )
        return
    await state.update_data(contest_text=text)
    await state.set_state(AdminState.contest_waiting_channel)
    await render_admin_panel(
        message.bot,
        message.from_user.id,
        f"{ce('users')} <b>2/3 — Kanal</b>\n\n"
        "Konkurs e'lon qilinadigan kanalni kiriting:\n"
        "<code>@kanal_nomi</code>, <code>-100123...</code> yoki <code>t.me/kanal</code>",
        admin_input_keyboard(),
        path="contests",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.message(
    AdminState.contest_waiting_channel, F.text, ~F.text.startswith("/"), IsAdminFilter()
)
async def contest_got_channel(
    message: Message, state: FSMContext
) -> None:
    channel = _parse_channel_ref(message.text)
    if not channel:
        await _show_admin_input(
            message,
            f"{ce('warning')} Kanal noto'g'ri. @username, -100... ID yoki t.me/kanal ko'rinishida kiriting.",
        )
        return
    await state.update_data(contest_channel=channel)
    await state.set_state(AdminState.contest_waiting_prize)
    await render_admin_panel(
        message.bot,
        message.from_user.id,
        f"{ce('trophy')} <b>3/3 — Sovrin</b>\n\n"
        "Sovrin tavsifini yozing (masalan: <code>10 000 so'm balans</code>).",
        admin_input_keyboard(),
        path="contests",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.message(
    AdminState.contest_waiting_prize, F.text, ~F.text.startswith("/"), IsAdminFilter()
)
async def contest_got_prize(
    message: Message,
    state: FSMContext,
    bot: Bot,
    contest_repo: ContestRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    prize = None if raw.lower() in {"yo'q", "yoq", "-", "none"} else raw[:200]
    data = await state.get_data()
    contest_text = str(data.get("contest_text") or "")
    channel = str(data.get("contest_channel") or "")

    contest_id = await contest_repo.create(
        admin_id=message.from_user.id,
        channel=channel,
        text=contest_text,
        prize=prize,
    )
    await state.clear()

    try:
        post = await bot.send_message(
            chat_id=_channel_chat_id(channel),
            text=_contest_post_text(
                {"text": contest_text, "prize": prize}
            ),
            reply_markup=_contest_join_keyboard(contest_id),
        )
        await contest_repo.set_message_id(contest_id, int(post.message_id))
    except Exception as exc:
        logger.warning("Failed to post contest #%s to %s: %s", contest_id, channel, exc)
        await audit_repo.log(
            message.from_user.id, "contest_post_failed", f"#{contest_id} {exc}"
        )
        await render_admin_panel(
            bot,
            message.from_user.id,
            f"{ce('alert')} <b>Konkurs #{contest_id} yaratildi, lekin kanalga post yuborib bo'lmadi.</b>\n\n"
            f"Sabab: <code>{html.escape(str(exc)[:200])}</code>\n"
            "Bot kanalda admin ekanligini va kanal nomini to'g'riligini tekshiring.",
            admin_contest_keyboard(),
            path="contests",
            chat_id=message.chat.id,
        )
        await delete_admin_input(message)
        return
    await audit_repo.log(message.from_user.id, "contest_create", f"#{contest_id} {channel}")

    await render_admin_panel(
        bot,
        message.from_user.id,
        f"{ce('check')} <b>Konkurs #{contest_id} e'lon qilindi!</b>\n\n"
        f"{ce('users')} Kanal: <code>{html.escape(channel)}</code>\n"
        f"{ce('trophy')} Sovrin: <b>{html.escape(str(prize) if prize else '—')}</b>\n\n"
        "G'olibni 'Faol konkurslar' orqali tanlang.",
        admin_contest_keyboard(),
        path="contests",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.callback_query(F.data.startswith("contest_admin:list"), IsAdminFilter())
@router.callback_query(F.data == "contest_admin:recent", IsAdminFilter())
async def contest_list_cb(callback: CallbackQuery, contest_repo: ContestRepository) -> None:
    if callback.data == "contest_admin:recent":
        contests = await contest_repo.list_recent()
        title = "So'nggi konkurslar"
    else:
        contests = await contest_repo.list_active()
        title = "Faol konkurslar"
    if callback.message:
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('trophy')} <b>{title}</b>\n\nKonkursni tanlang:",
            admin_contests_list_keyboard(contests),
            path="contests:list",
            message=callback.message,
        )
    await callback.answer()


@router.callback_query(F.data.startswith("contest_admin:view:"), IsAdminFilter())
async def contest_view_cb(
    callback: CallbackQuery, contest_repo: ContestRepository
) -> None:
    try:
        contest_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri konkurs.", show_alert=True)
        return
    contest = await contest_repo.get(contest_id)
    if not contest:
        await callback.answer("Konkurs topilmadi.", show_alert=True)
        return
    participants = await contest_repo.get_participants(contest_id)
    status_label = "🟢 Faol" if contest["status"] == "active" else "⚫ Yakunlangan"
    winner_line = ""
    if contest.get("winner_id"):
        winner_line = f"\n{ce('crown')} G'olib: <code>{contest['winner_id']}</code>"
    text = (
        f"{ce('trophy')} <b>Konkurs #{contest_id}</b> ({status_label})\n\n"
        f"{ce('users')} Kanal: <code>{html.escape(str(contest['channel']))}</code>\n"
        f"{ce('memo')} Matn: {html.escape(str(contest['text'])[:300])}\n"
        f"{ce('trophy')} Sovrin: <b>{html.escape(str(contest.get('prize') or '—'))}</b>\n"
        f"{ce('users')} Ishtirokchilar: <b>{len(participants)}</b> ta{winner_line}"
    )
    if callback.message:
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            text,
            admin_contest_detail_keyboard(contest_id, contest["status"] == "active"),
            path=f"contests:detail:{contest_id}",
            message=callback.message,
        )
    await callback.answer()


@router.callback_query(F.data.startswith("contest_admin:finish:"), IsAdminFilter())
async def contest_finish_cb(
    callback: CallbackQuery,
    contest_repo: ContestRepository,
) -> None:
    try:
        contest_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri konkurs.", show_alert=True)
        return
    contest = await contest_repo.get(contest_id)
    if not contest or contest["status"] != "active":
        await callback.answer("Konkurs topilmadi yoki allaqachon yakunlangan.", show_alert=True)
        return
    participants = await contest_repo.get_participants(contest_id)
    if not participants:
        await callback.answer("Hozircha ishtirokchilar yo'q.", show_alert=True)
        return

    if callback.message:
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('warning')} <b>Konkursni yakunlash</b>\n\n"
            f"#{contest_id} konkursidagi {len(participants)} ishtirokchidan g'olib "
            "tasodifiy tanlanadi va kanalga e'lon qilinadi. Davom etasizmi?",
            admin_confirm_keyboard(f"contest_admin:finish_confirm:{contest_id}"),
            path=f"contests:detail:{contest_id}",
            message=callback.message,
        )
    await callback.answer()


@router.callback_query(
    F.data.startswith("contest_admin:finish_confirm:"), IsAdminFilter()
)
async def contest_finish_confirm_cb(
    callback: CallbackQuery,
    bot: Bot,
    contest_repo: ContestRepository,
    audit_repo: AuditRepository,
) -> None:
    try:
        contest_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri konkurs.", show_alert=True)
        return
    contest = await contest_repo.get(contest_id)
    if not contest or contest["status"] != "active":
        await callback.answer("Konkurs topilmadi yoki allaqachon yakunlangan.", show_alert=True)
        return
    participants = await contest_repo.get_participants(contest_id)
    if not participants:
        await callback.answer("Hozircha ishtirokchilar yo'q.", show_alert=True)
        return

    winner = random.choice(participants)
    winner_id = int(winner["user_id"])
    winner_label = (
        f"@{winner['username']}" if winner.get("username") else f"ID:{winner_id}"
    )
    await contest_repo.finish(contest_id, winner_id)
    await audit_repo.log(
        callback.from_user.id, "contest_finish", f"#{contest_id} winner={winner_id}"
    )

    prize = contest.get("prize")
    announce = (
        f"{ce('party')} <b>KONKURS YAKUNLANDI!</b>\n\n"
        f"{ce('crown')} G'olib: <b>{html.escape(winner_label)}</b>\n"
        + (f"{ce('trophy')} Sovrin: <b>{html.escape(str(prize))}</b>\n" if prize else "")
        + f"{ce('sparkle')} Tabriklaymiz! 🎉"
    )
    try:
        await bot.send_message(
            chat_id=_channel_chat_id(str(contest["channel"])),
            text=announce,
        )
    except Exception as exc:
        logger.warning("Failed to announce contest winner in channel: %s", exc)

    try:
        fallback = (
            f"{ce('crown')} <b>Tabriklaymiz!</b> Siz #{contest_id}-konkurs g'olibi bo'ldingiz!\n\n"
            + (f"Sovrin: <b>{html.escape(str(prize))}</b>\n\n" if prize else "")
            + "Admin siz bilan aloqaga chiqadi."
        )
        await bot_send_rich_or_fallback(
            bot,
            winner_id,
            build_panel_rich_message(
                "Konkurs g'olibi",
                "crown",
                kv=[("Konkurs", f"#{contest_id}")]
                + ([("Sovrin", str(prize))] if prize else []),
                paragraphs=["Tabriklaymiz! Admin siz bilan aloqaga chiqadi."],
                footer=[rich_ce("party"), " Omad tilaymiz"],
            ),
            fallback_html=fallback,
        )
    except Exception as exc:
        logger.warning("Failed to DM contest winner %s: %s", winner_id, exc)

    if callback.message:
        participants = await contest_repo.get_participants(contest_id)
        text = (
            f"{ce('trophy')} <b>Konkurs #{contest_id}</b> (⚫ Yakunlangan)\n\n"
            f"{ce('users')} Kanal: <code>{html.escape(str(contest['channel']))}</code>\n"
            f"{ce('crown')} G'olib: <b>{html.escape(winner_label)}</b>\n"
            f"{ce('users')} Ishtirokchilar: <b>{len(participants)}</b> ta"
        )
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            text,
            admin_contest_detail_keyboard(contest_id, False),
            path=f"contests:detail:{contest_id}",
            message=callback.message,
        )
    await callback.answer("G'olib tanlandi!")


@router.callback_query(F.data.startswith("contest_join:"))
async def contest_join_cb(
    callback: CallbackQuery,
    contest_repo: ContestRepository,
) -> None:
    try:
        contest_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        await callback.answer("Noto'g'ri konkurs.", show_alert=True)
        return
    contest = await contest_repo.get(contest_id)
    if not contest or contest["status"] != "active":
        await callback.answer("Bu konkurs yakunlangan.", show_alert=True)
        return
    added = await contest_repo.add_participant(
        contest_id, callback.from_user.id, callback.from_user.username
    )
    if added:
        await callback.answer("🎉 Qatnashdingiz! Omad tilaymiz!", show_alert=False)
    else:
        await callback.answer("Siz allaqachon qatnashgansiz!", show_alert=False)
