import logging
from typing import Any
import aiohttp


logger = logging.getLogger(__name__)


def extract_error_code(error: Any, default: str = "unknown_error") -> str:
    if isinstance(error, dict):
        code = error.get("code") or error.get("message")
        return str(code) if code else default
    if error:
        return str(error)
    return default


class GifterService:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=20)
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            self._session = aiohttp.ClientSession(timeout=timeout, headers=headers)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _request(
        self, method: str, endpoint: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self.base_url:
            return {"ok": False, "error": "not_configured"}
        session = await self._get_session()
        url = f"{self.base_url}{endpoint}"
        try:
            async with session.request(method, url, json=payload) as resp:
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return {
                        "ok": False,
                        "status_code": resp.status,
                        "error": "invalid_response",
                    }
                data.setdefault("status_code", resp.status)
                if resp.status in (200, 202) and data.get("ok", True):
                    data.setdefault("ok", True)
                else:
                    data.setdefault("ok", False)
                return data
        except aiohttp.ClientError as exc:
            logger.error("Gifterbot API network error on %s: %s", endpoint, exc)
            return {"ok": False, "error": "network_error", "detail": str(exc)}
        except Exception as exc:
            logger.error("Gifterbot API unexpected error on %s: %s", endpoint, exc)
            return {"ok": False, "error": "unexpected_error", "detail": str(exc)}

    async def get_api_info(self) -> dict[str, Any]:
        return await self._request("GET", "")

    async def create_post_stars_order(
        self, link: str, stars: int, client_ref: str
    ) -> dict[str, Any]:
        payload = {
            "link": link,
            "stars": stars,
            "client_ref": client_ref,
            "wait": False,
        }
        return await self._request("POST", "/v1/post-stars", payload)

    async def get_order_status(self, external_id: int | str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/orders/{external_id}")

    async def get_balance(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/balance")

    async def get_price_info(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/price")

    async def get_gifts_catalog(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/gifts")

    async def buy_gift(
        self,
        gift_id: str,
        to: str,
        client_ref: str,
        anonymous: bool = False,
        text: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "gift": gift_id,
            "to": to,
            "anonymous": anonymous,
            "client_ref": client_ref,
            "wait": False,
        }
        if text:
            payload["text"] = text[:128]
        return await self._request("POST", "/v1/gifts/buy", payload)

    async def get_gift_order_status(self, external_id: int | str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/gifts/orders/{external_id}")

    async def get_rental_nfts(self) -> dict[str, Any]:
        for endpoint in ("/v1/nfts", "/v1/rent/nfts"):
            resp = await self._request("GET", endpoint)
            if resp.get("ok"):
                return resp
            if extract_error_code(resp.get("error")) != "not_found":
                return resp
        return {
            "ok": False,
            "status_code": 404,
            "error": {
                "code": "nft_rent_not_supported",
                "message": "API serverda NFT rent endpointi mavjud emas.",
            },
        }
