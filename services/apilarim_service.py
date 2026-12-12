import asyncio
import json
import logging
import time
from typing import Any
from urllib.parse import quote

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_APILARIM_API_URL = "https://69544e6345d5c.xvest5.ru/ApilarimBot/api/v2"


class ApilarimService:
    """Async client for the ApilarimBot API v2 (stars, premium, gifts, NFT)."""

    def __init__(self, base_url: str = "", api_key: str = "") -> None:
        self.base_url = (base_url or DEFAULT_APILARIM_API_URL).strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._session: aiohttp.ClientSession | None = None

    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def _get_cached(self, key: str) -> Any | None:
        entry = self._cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._cache.pop(key, None)
            return None
        return value

    def _set_cached(self, key: str, value: Any, ttl_seconds: float = 60.0) -> None:
        self._cache[key] = (time.monotonic() + ttl_seconds, value)

    def invalidate_cache(self, prefix: str = "") -> None:
        if not prefix:
            self._cache.clear()
            return
        for key in [k for k in self._cache if k.startswith(prefix)]:
            self._cache.pop(key, None)

    @staticmethod
    def make_idempotency_key(prefix: str = "fstars") -> str:
        import secrets

        return f"{prefix}-{int(time.time() * 1000)}-{secrets.token_hex(6)}"

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> dict[str, Any]:
        if not self.api_key:
            return {
                "ok": False,
                "httpStatus": 503,
                "code": "API_NOT_CONFIGURED",
                "message": "API kaliti serverda sozlanmagan.",
            }

        clean_endpoint = endpoint if endpoint.startswith("/") else f"/{endpoint}"
        url = f"{self.base_url}{clean_endpoint}"
        params = {
            str(k): str(v)
            for k, v in (query or {}).items()
            if v is not None and str(v).strip() != ""
        }
        headers = {
            "Accept": "application/json",
            "X-API-Key": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["X-Idempotency-Key"] = str(idempotency_key)[:128]

        try:
            session = await self._get_session()
            async with session.request(
                method,
                url,
                params=params or None,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout_seconds),
            ) as resp:
                raw_text = await resp.text()
                try:
                    data = json.loads(raw_text) if raw_text else {}
                except Exception:
                    data = {
                        "ok": False,
                        "code": "INVALID_RESPONSE",
                        "message": "API javobi JSON formatida emas.",
                    }

                if isinstance(data, dict) and "ok" in data:
                    return {**data, "httpStatus": resp.status}
                if resp.status >= 400:
                    return {
                        "ok": False,
                        "httpStatus": resp.status,
                        "code": (
                            data.get("code") if isinstance(data, dict) else None
                        )
                        or f"HTTP_{resp.status}",
                        "message": (
                            data.get("message") if isinstance(data, dict) else None
                        )
                        or f"API xatosi ({resp.status})",
                        "raw": data,
                    }
                return {"ok": True, "httpStatus": resp.status, "result": data}
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "httpStatus": 504,
                "code": "PROVIDER_TIMEOUT",
                "message": "API serveridan javob kelishi kechikdi. Iltimos, qayta urining.",
            }
        except Exception as exc:
            logger.warning("Apilarim API request failed: %s", exc)
            return {
                "ok": False,
                "httpStatus": 502,
                "code": "NETWORK_ERROR",
                "message": "API serveriga ulanib bo‘lmadi.",
            }

    async def get_pricing(self, force: bool = False) -> dict[str, Any]:
        if not force:
            cached = self._get_cached("pricing")
            if cached is not None:
                return cached
        resp = await self._request("GET", "/pricing")
        if resp.get("ok"):
            self._set_cached("pricing", resp, 60)
        return resp

    async def get_services_status(self) -> dict[str, Any]:
        return await self._request("GET", "/services/status")

    async def get_balance(self) -> dict[str, Any]:
        return await self._request("GET", "/balance")

    async def get_orders(self, limit: int = 30) -> dict[str, Any]:
        clean_limit = min(100, max(1, int(limit) or 30))
        return await self._request("GET", "/orders", query={"limit": clean_limit})

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", f"/order/{quote(str(order_id), safe='')}"
        )

    async def get_project_stats(self) -> dict[str, Any]:
        return await self._request("GET", "/project/stats")

    async def get_user_info(self, username: str) -> dict[str, Any]:
        clean = str(username or "").strip().lstrip("@")
        return await self._request("POST", "/getInfo", body={"username": clean})

    async def buy_stars(
        self,
        *,
        username: str,
        amount: int,
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        clean = str(username or "").strip().lstrip("@")
        payload: dict[str, Any] = {"username": clean, "amount": int(amount)}
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/stars/buy",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("stars"),
            timeout_seconds=120,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    async def buy_premium(
        self,
        *,
        username: str,
        duration: int,
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        clean = str(username or "").strip().lstrip("@")
        payload: dict[str, Any] = {"username": clean, "duration": int(duration)}
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/premium/buy",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("premium"),
            timeout_seconds=120,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    async def get_gifts(self, force: bool = False) -> dict[str, Any]:
        if not force:
            cached = self._get_cached("gifts")
            if cached is not None:
                return cached
        resp = await self._request("GET", "/gifts")
        if resp.get("ok"):
            self._set_cached("gifts", resp, 60)
        return resp

    async def buy_gift(
        self,
        *,
        username: str,
        gift_id: str,
        comment: str = "",
        anonymous: bool = False,
        account: str = "user",
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        clean = str(username or "").strip().lstrip("@")
        payload: dict[str, Any] = {
            "username": clean,
            "gift_id": str(gift_id),
            "anonymous": bool(anonymous),
            "account": account or "user",
        }
        trimmed = str(comment or "").strip()
        if trimmed:
            payload["comment"] = trimmed[:128]
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/gift/buy",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("gift"),
            timeout_seconds=120,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    # ----- NFT Gift Rental (/rent/*) -----
    async def get_rent_collections(self, force: bool = False) -> dict[str, Any]:
        if not force:
            cached = self._get_cached("rent_collections")
            if cached is not None:
                return cached
        resp = await self._request("GET", "/rent/collections")
        if resp.get("ok"):
            self._set_cached("rent_collections", resp, 120)
        return resp

    async def get_rent_attributes(self, collection_address: str) -> dict[str, Any]:
        cache_key = f"rent_attrs:{collection_address}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached
        resp = await self._request(
            "GET",
            "/rent/attributes",
            query={"collection_address": collection_address},
        )
        if resp.get("ok"):
            self._set_cached(cache_key, resp, 120)
        return resp

    async def get_rent_gifts(
        self,
        *,
        collection_address: str = "",
        model: str = "",
        backdrop: str = "",
        symbol: str = "",
        sort_by: str = "price_per_day",
        search: str = "",
        min_days: Any = "",
        max_days: Any = "",
        limit: int = 24,
        cursor: str = "",
    ) -> dict[str, Any]:
        try:
            clean_limit = min(100, max(1, int(limit) or 24))
        except (TypeError, ValueError):
            clean_limit = 24
        return await self._request(
            "GET",
            "/rent/gifts",
            query={
                "collection_address": collection_address,
                "model": model,
                "backdrop": backdrop,
                "symbol": symbol,
                "sort_by": sort_by,
                "search": search,
                "min_days": min_days,
                "max_days": max_days,
                "limit": clean_limit,
                "cursor": cursor,
            },
        )

    async def get_rent_quote(self, *, nft_address: str, days: int) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/rent/quote",
            query={"nft_address": nft_address, "days": days},
        )

    async def buy_rent(
        self,
        *,
        nft_address: str,
        days: int,
        customer_id: str = "",
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "nft_address": str(nft_address).strip(),
            "days": int(days),
        }
        if customer_id:
            payload["customer_id"] = str(customer_id).strip()
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/rent/buy",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("rent"),
            timeout_seconds=180,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    async def extend_rent(
        self,
        *,
        nft_address: str = "",
        order_id: str = "",
        days: int,
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"days": int(days)}
        if nft_address:
            payload["nft_address"] = str(nft_address).strip()
        if order_id:
            payload["order_id"] = str(order_id).strip()
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/rent/extend",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("rext"),
            timeout_seconds=180,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    async def get_my_rentals(self, customer_id: str = "") -> dict[str, Any]:
        query = {"customer_id": str(customer_id).strip()} if customer_id else None
        return await self._request("GET", "/rent/my", query=query)

    async def tg_connect(self, customer_id: str) -> dict[str, Any]:
        body = {"customer_id": str(customer_id)} if customer_id else {}
        return await self._request(
            "POST", "/rent/tg/connect", body=body, timeout_seconds=60
        )

    async def tg_status(self, customer_id: str) -> dict[str, Any]:
        query = {"customer_id": str(customer_id)} if customer_id else {}
        return await self._request("GET", "/rent/tg/status", query=query)

    async def tg_display(self, *, nft_address: str, customer_id: str) -> dict[str, Any]:
        body: dict[str, Any] = {"nft_address": str(nft_address).strip()}
        if customer_id:
            body["customer_id"] = str(customer_id)
        return await self._request(
            "POST", "/rent/tg/display", body=body, timeout_seconds=60
        )

    async def tg_disconnect(self, customer_id: str) -> dict[str, Any]:
        body = {"customer_id": str(customer_id)} if customer_id else {}
        return await self._request("POST", "/rent/tg/disconnect", body=body)

    # ----- NFT Gift Sales (/nft/*) -----
    async def get_nft_collections(self, force: bool = False) -> dict[str, Any]:
        if not force:
            cached = self._get_cached("nft_collections")
            if cached is not None:
                return cached
        resp = await self._request("GET", "/nft/collections")
        if resp.get("ok"):
            self._set_cached("nft_collections", resp, 120)
        return resp

    async def get_nft_gifts(
        self,
        *,
        collection_address: str = "",
        sort_by: str = "min_bid_asc",
        search: str = "",
        limit: int = 30,
        cursor: str = "",
    ) -> dict[str, Any]:
        try:
            clean_limit = min(100, max(1, int(limit) or 30))
        except (TypeError, ValueError):
            clean_limit = 30
        return await self._request(
            "GET",
            "/nft/gifts",
            query={
                "collection_address": collection_address,
                "sort_by": sort_by,
                "search": search,
                "limit": clean_limit,
                "cursor": cursor,
            },
        )

    async def get_nft_quote(self, nft_address: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/nft/quote",
            query={"nft_address": str(nft_address).strip()},
        )

    async def buy_nft(
        self,
        *,
        nft_address: str,
        wallet_address: str = "",
        username: str = "",
        customer_id: str = "",
        sale_price_uzs: float | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"nft_address": str(nft_address).strip()}
        if wallet_address:
            payload["wallet_address"] = str(wallet_address).strip()
        if username:
            payload["username"] = str(username).strip().lstrip("@")
        if customer_id:
            payload["customer_id"] = str(customer_id).strip()
        if sale_price_uzs is not None and sale_price_uzs > 0:
            payload["sale_price_uzs"] = round(float(sale_price_uzs))
        resp = await self._request(
            "POST",
            "/nft/buy",
            body=payload,
            idempotency_key=idempotency_key or self.make_idempotency_key("nftbuy"),
            timeout_seconds=180,
        )
        if resp.get("ok"):
            self.invalidate_cache("balance")
        return resp

    async def get_my_nfts(self, customer_id: str = "") -> dict[str, Any]:
        query = {"customer_id": str(customer_id)} if customer_id else {}
        return await self._request("GET", "/nft/my", query=query)
