from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from config import Config
    from database.repositories import AdminRepository

ADMIN_ROLES = frozenset({"super", "admin"})


class AdminService:
    def __init__(self, repo: AdminRepository, config: Config) -> None:
        self.repo = repo
        self.config = config

    def _env_admin_ids(self) -> set[int]:
        return set(self.config.admin_ids)

    async def bootstrap(self) -> None:
        for user_id in self.config.admin_ids:
            await self.repo.upsert(user_id, "super", None)

    async def is_admin(self, user_id: int) -> bool:
        if user_id in self._env_admin_ids():
            return True
        return await self.repo.get(user_id) is not None

    async def role(self, user_id: int) -> str | None:
        if user_id in self._env_admin_ids():
            return "super"
        row = await self.repo.get(user_id)
        return str(row["role"]) if row else None

    async def is_super(self, user_id: int) -> bool:
        return await self.role(user_id) == "super"

    async def admin_ids(self) -> set[int]:
        ids = self._env_admin_ids()
        for row in await self.repo.list_all():
            ids.add(int(row["user_id"]))
        return ids

    async def list_admins(self) -> list[dict[str, Any]]:
        env_ids = self._env_admin_ids()
        rows = await self.repo.list_all()
        seen: set[int] = set()
        admins: list[dict[str, Any]] = []
        for row in rows:
            uid = int(row["user_id"])
            seen.add(uid)
            admins.append(
                {
                    "user_id": uid,
                    "role": "super" if uid in env_ids else str(row["role"]),
                    "env": uid in env_ids,
                    "username": row.get("username"),
                    "full_name": row.get("full_name"),
                    "added_by": row.get("added_by"),
                    "created_at": row.get("created_at"),
                }
            )
        for uid in env_ids - seen:
            admins.append(
                {
                    "user_id": uid,
                    "role": "super",
                    "env": True,
                    "username": None,
                    "full_name": None,
                    "added_by": None,
                    "created_at": None,
                }
            )
        admins.sort(key=lambda item: (item["role"] != "super", item["user_id"]))
        return admins

    async def add_admin(
        self, user_id: int, role: str, added_by: int
    ) -> str:
        if role not in ADMIN_ROLES:
            raise ValueError("Invalid admin role")
        await self.repo.upsert(user_id, role, added_by)
        return role

    async def remove_admin(self, user_id: int) -> bool:
        if user_id in self._env_admin_ids():
            return False
        return await self.repo.delete(user_id)

    async def set_role(self, user_id: int, role: str) -> bool:
        if role not in ADMIN_ROLES:
            raise ValueError("Invalid admin role")
        if user_id in self._env_admin_ids():
            return role == "super"
        if await self.repo.get(user_id) is None:
            return False
        return await self.repo.set_role(user_id, role)
