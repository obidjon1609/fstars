from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message
from config import Config

if TYPE_CHECKING:
    from services.text_service import TextService


class IsAdminFilter(BaseFilter):
    async def __call__(
        self, event: Message | CallbackQuery, config: Config
    ) -> bool:
        user = event.from_user
        if user is None:
            return False
        return user.id in config.admin_ids


class DynamicButtonFilter(BaseFilter):
    def __init__(self, text_key: str) -> None:
        self.text_key = text_key

    async def __call__(
        self, message: Message, text_service: TextService
    ) -> bool:
        if not message.text:
            return False
        incoming = message.text.strip()
        label, _ = text_service.get_button(self.text_key)
        if incoming == label.strip():
            return True
        from database.db import LEGACY_DEFAULT_BOT_TEXTS

        legacy = LEGACY_DEFAULT_BOT_TEXTS.get(self.text_key)
        return bool(legacy and incoming == legacy.strip())
