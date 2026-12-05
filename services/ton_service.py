import base64
from decimal import Decimal, ROUND_CEILING
import logging
import math
import time
from typing import Any
from urllib.parse import quote
import aiohttp


logger = logging.getLogger(__name__)
NANO_TON = 1_000_000_000


def uzs_to_stars(amount_uzs: int, stars_uzs_rate: int) -> int:
    rate = max(1, int(stars_uzs_rate))
    return max(1, math.ceil(int(amount_uzs) / rate))


def uzs_to_nano_ton(amount_uzs: int, ton_uzs_rate: int) -> int:
    rate = max(1, int(ton_uzs_rate))
    ton_val = (Decimal(amount_uzs) / Decimal(rate)).quantize(
        Decimal("0.0001"), rounding=ROUND_CEILING
    )
    return max(1_000_000, int(ton_val * NANO_TON))


def build_ton_transfer_link(wallet: str, amount_nano: int, comment: str) -> str:
    return f"ton://transfer/{wallet}?amount={amount_nano}&text={quote(comment)}"


class TonService:
    def __init__(
        self,
        ton_api_url: str = "https://tonapi.io/v2",
        ton_api_key: str = "",
    ) -> None:
        self.ton_api_url = ton_api_url.rstrip("/") or "https://tonapi.io/v2"
        self.ton_api_key = ton_api_key.strip()
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15)
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def find_matching_payment(
        self,
        wallet: str,
        expected_nano: int,
        expected_comment: str,
        max_age_seconds: int = 86400,
    ) -> str | None:
        wallet = wallet.strip()
        comment = expected_comment.strip()
        if not wallet or not comment or expected_nano <= 0:
            return None

        min_nano = int(expected_nano * 0.99)
        cutoff = int(time.time()) - max_age_seconds
        session = await self._get_session()

        # 1. Try tonapi.io v2
        try:
            url = f"{self.ton_api_url}/blockchain/accounts/{quote(wallet)}/transactions?limit=30"
            headers = (
                {"Authorization": f"Bearer {self.ton_api_key}"}
                if self.ton_api_key
                else {}
            )
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    for tx in data.get("transactions") or []:
                        if int(tx.get("utime") or 0) < cutoff:
                            continue
                        in_msg = tx.get("in_msg") or {}
                        value = int(in_msg.get("value") or 0)
                        if value < min_nano:
                            continue
                        decoded = in_msg.get("decoded_body") or {}
                        text = str(decoded.get("text") or "").strip()
                        if text == comment and tx.get("hash"):
                            return str(tx["hash"])
        except Exception as exc:
            logger.warning("tonapi.io check failed: %s", exc)

        # 2. Fallback to toncenter.com v2
        try:
            url = f"https://toncenter.com/api/v2/getTransactions?address={quote(wallet)}&limit=30"
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    for tx in data.get("result") or []:
                        if int(tx.get("utime") or 0) < cutoff:
                            continue
                        in_msg = tx.get("in_msg") or {}
                        value = int(in_msg.get("value") or 0)
                        if value < min_nano:
                            continue
                        msg_text = str(in_msg.get("message") or "").strip()
                        if not msg_text and isinstance(in_msg.get("msg_data"), dict):
                            b64 = in_msg["msg_data"].get("text")
                            if b64:
                                try:
                                    msg_text = base64.b64decode(b64).decode("utf-8", "ignore").strip()
                                except Exception:
                                    pass
                        tx_id = (tx.get("transaction_id") or {}).get("hash")
                        if msg_text == comment and tx_id:
                            return str(tx_id)
        except Exception as exc:
            logger.warning("toncenter.com check failed: %s", exc)

        return None
