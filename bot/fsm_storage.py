import json
from typing import Any, Dict, Optional

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey

from database.db import DatabaseManager


class PostgresStorage(BaseStorage):
    """FSM storage that survives serverless cold starts."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _key(key: StorageKey) -> str:
        return (
            f"{key.bot_id}:{key.chat_id}:{key.user_id}:"
            f"{key.thread_id or 0}:{key.destiny}"
        )

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        value = state.state if isinstance(state, State) else state
        await self.db.get_connection().execute(
            "INSERT INTO fsm_state (key, state) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET state = EXCLUDED.state",
            (self._key(key), value),
        )

    async def get_state(self, key: StorageKey) -> Optional[str]:
        cursor = await self.db.get_connection().execute(
            "SELECT state FROM fsm_state WHERE key = ?", (self._key(key),)
        )
        row = await cursor.fetchone()
        return row["state"] if row else None

    async def set_data(self, key: StorageKey, data: Dict[str, Any]) -> None:
        await self.db.get_connection().execute(
            "INSERT INTO fsm_state (key, data) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET data = EXCLUDED.data",
            (self._key(key), json.dumps(data, default=str)),
        )

    async def get_data(self, key: StorageKey) -> Dict[str, Any]:
        cursor = await self.db.get_connection().execute(
            "SELECT data FROM fsm_state WHERE key = ?", (self._key(key),)
        )
        row = await cursor.fetchone()
        if not row or not row["data"]:
            return {}
        try:
            return json.loads(row["data"])
        except ValueError:
            return {}

    async def close(self) -> None:
        return None
