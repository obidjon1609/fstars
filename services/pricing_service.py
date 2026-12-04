import asyncio
import logging
import math
from decimal import Decimal, InvalidOperation

from services.gifter_service import GifterService
from services.text_service import TextService


logger = logging.getLogger(__name__)


class PricingService:
    def __init__(
        self, gifter_service: GifterService, text_service: TextService
    ) -> None:
        self.gifter_service = gifter_service
        self.text_service = text_service

    async def sync_post_star_price(self) -> bool:
        if self.text_service.get_setting("auto_price_enabled", "1") != "1":
            return False

        response = await self.gifter_service.get_price_info()
        if not response.get("ok"):
            logger.warning("Automatic pricing skipped: provider price request failed")
            return False

        result = response.get("result")
        if not isinstance(result, dict):
            logger.warning("Automatic pricing skipped: invalid provider price response")
            return False

        try:
            provider_price = Decimal(str(result["price_per_star"]))
            markup = Decimal(self.text_service.get_setting("price_markup_percent", "20"))
        except (KeyError, InvalidOperation, ValueError):
            logger.warning("Automatic pricing skipped: invalid price or markup")
            return False

        if not provider_price.is_finite() or provider_price <= 0:
            logger.warning("Automatic pricing skipped: provider price must be positive")
            return False
        if not markup.is_finite() or markup < 0 or markup > 500:
            logger.warning("Automatic pricing skipped: markup must be between 0 and 500")
            return False

        currency = str(result.get("currency", "UZS")).upper()
        if currency not in {"UZS", "SUM"}:
            logger.warning("Automatic pricing skipped: unsupported currency %s", currency)
            return False

        sell_price = math.ceil(provider_price * (Decimal(100) + markup) / Decimal(100))
        await self.text_service.set_setting("post_star_price_uzs", str(sell_price))
        logger.info(
            "Updated Post Star sell price from provider: cost=%s, markup=%s%%, sell=%s UZS",
            provider_price,
            markup,
            sell_price,
        )
        return True

    async def run(self, interval_seconds: int = 300) -> None:
        while True:
            try:
                await self.sync_post_star_price()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Automatic Post Star price sync failed")
            await asyncio.sleep(interval_seconds)
