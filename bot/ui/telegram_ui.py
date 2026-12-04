import logging
from typing import Any
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message
from bot.ui.custom_emojis import strip_custom_emojis_html, strip_keyboard_custom_emojis


logger = logging.getLogger(__name__)


def _is_emoji_fallback_error(exc: TelegramBadRequest) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "custom_emoji",
            "emoji",
            "icon_custom_emoji_id",
            "button_icon",
            "premium",
            "document_invalid",
        )
    )


async def safe_send_message(
    bot: Bot,
    chat_id: int | str,
    text: str,
    reply_markup: Any = None,
    message_effect_id: str | None = None,
    **kwargs: Any,
) -> Message:
    try:
        return await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            message_effect_id=message_effect_id,
            **kwargs,
        )
    except TelegramBadRequest as exc:
        if message_effect_id and "effect" in str(exc).lower():
            return await safe_send_message(
                bot,
                chat_id,
                text,
                reply_markup=reply_markup,
                message_effect_id=None,
                **kwargs,
            )
        if _is_emoji_fallback_error(exc):
            logger.warning("Custom emoji rejected on send_message, using fallback: %s", exc)
            return await bot.send_message(
                chat_id=chat_id,
                text=strip_custom_emojis_html(text),
                reply_markup=strip_keyboard_custom_emojis(reply_markup),
                **kwargs,
            )
        raise


async def safe_answer(
    message: Message,
    text: str,
    reply_markup: Any = None,
    message_effect_id: str | None = None,
    **kwargs: Any,
) -> Message:
    try:
        return await message.answer(
            text=text,
            reply_markup=reply_markup,
            message_effect_id=message_effect_id,
            **kwargs,
        )
    except TelegramBadRequest as exc:
        if message_effect_id and "effect" in str(exc).lower():
            return await safe_answer(
                message,
                text,
                reply_markup=reply_markup,
                message_effect_id=None,
                **kwargs,
            )
        if _is_emoji_fallback_error(exc):
            logger.warning("Custom emoji rejected on message.answer, using fallback: %s", exc)
            return await message.answer(
                text=strip_custom_emojis_html(text),
                reply_markup=strip_keyboard_custom_emojis(reply_markup),
                **kwargs,
            )
        raise


async def safe_edit_text(
    message: Message,
    text: str,
    reply_markup: Any = None,
    **kwargs: Any,
) -> Message | bool:
    try:
        return await message.edit_text(
            text=text,
            reply_markup=reply_markup,
            **kwargs,
        )
    except TelegramBadRequest as exc:
        msg = str(exc).lower()
        if "message is not modified" in msg:
            return False
        if _is_emoji_fallback_error(exc):
            logger.warning("Custom emoji rejected on edit_text, using fallback: %s", exc)
            try:
                return await message.edit_text(
                    text=strip_custom_emojis_html(text),
                    reply_markup=strip_keyboard_custom_emojis(reply_markup),
                    **kwargs,
                )
            except TelegramBadRequest as inner_exc:
                if "message is not modified" in str(inner_exc).lower():
                    return False
                raise
        raise


async def safe_edit_reply_markup(message: Message, reply_markup: Any = None) -> None:
    try:
        await message.edit_reply_markup(reply_markup=reply_markup)
    except Exception:
        pass
