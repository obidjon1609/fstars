import html
from typing import Any
from database.db import DEFAULT_BOT_TEXTS, DEFAULT_SETTINGS
from database.repositories import SettingsRepository, TextRepository


class TextService:
    def __init__(
        self, text_repo: TextRepository, settings_repo: SettingsRepository
    ) -> None:
        self.text_repo = text_repo
        self.settings_repo = settings_repo
        self._texts: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, str] = {}

    async def refresh(self) -> None:
        rows = await self.text_repo.get_all()
        self._texts = {row["key"]: row for row in rows}
        self._settings = await self.settings_repo.get_all()

    def get_text(self, key: str, **kwargs: Any) -> str:
        entry = self._texts.get(key)
        raw = entry["value"] if entry else key
        if kwargs:
            try:
                safe_kwargs = {
                    name: html.escape(str(value), quote=False)
                    for name, value in kwargs.items()
                }
                return raw.format(**safe_kwargs)
            except (KeyError, ValueError, IndexError):
                return raw
        return raw

    def get_button(self, key: str) -> tuple[str, str | None]:
        entry = self._texts.get(key)
        if not entry:
            return key, None
        return entry["value"], entry.get("custom_emoji_id")

    def get_all_texts(self) -> list[dict[str, Any]]:
        return list(self._texts.values())

    def get_text_entry(self, key: str) -> dict[str, Any] | None:
        return self._texts.get(key)

    async def update_text(
        self, key: str, value: str, custom_emoji_id: str | None = None
    ) -> None:
        await self.text_repo.update_text(key, value, custom_emoji_id)
        await self.refresh()

    async def reset_text(self, key: str) -> bool:
        for default_key, _, _, default_val, default_emoji in DEFAULT_BOT_TEXTS:
            if default_key == key:
                await self.text_repo.update_text(key, default_val, default_emoji)
                await self.refresh()
                return True
        return False

    def get_setting(self, key: str, default: str = "") -> str:
        return self._settings.get(key, DEFAULT_SETTINGS.get(key, default))

    def get_int_setting(self, key: str, default: int = 0) -> int:
        val = self.get_setting(key, str(default))
        try:
            return int(val)
        except ValueError:
            return default

    async def set_setting(self, key: str, value: str) -> None:
        await self.settings_repo.set_value(key, value)
        await self.refresh()
