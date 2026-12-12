import asyncio
import logging
import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from services.gifter_service import GifterService
from services.text_service import TextService


logger = logging.getLogger(__name__)

_STAR_COUNT_RE = re.compile(r"(\d+)")


def nft_price_markup_factor(text_service: TextService) -> Decimal:
    mode = text_service.get_setting("nft_markup_mode", "percent")
    if mode == "multiplier":
        try:
            multiplier = Decimal(
                text_service.get_setting("nft_markup_multiplier", "1.2").replace(
                    ",", "."
                )
            )
        except (InvalidOperation, ValueError):
            logger.warning("Invalid NFT price multiplier; using 1.2x")
            return Decimal("1.2")
        if not multiplier.is_finite() or not Decimal("1") <= multiplier <= Decimal("100"):
            logger.warning("NFT price multiplier must be between 1 and 100; using 1.2x")
            return Decimal("1.2")
        return multiplier

    raw_percent = text_service.get_setting(
        "nft_markup_percent", text_service.get_setting("price_markup_percent", "20")
    )
    try:
        percent = Decimal(raw_percent)
    except (InvalidOperation, ValueError):
        logger.warning("Invalid NFT price percentage; using 20%")
        percent = Decimal("20")
    if not percent.is_finite() or not Decimal("0") <= percent <= Decimal("500"):
        logger.warning("NFT price percentage must be between 0 and 500; using 20%")
        percent = Decimal("20")
    return (Decimal("100") + percent) / Decimal("100")


def _stars_product_count(product: dict[str, Any]) -> int | None:
    for source in (product.get("api_code"), product.get("title")):
        if not source:
            continue
        match = _STAR_COUNT_RE.search(str(source))
        if match:
            return int(match.group(1))
    return None


async def sync_star_prices(
    text_service: TextService, product_repo: Any, old_rate: int
) -> int:
    """Align every star-denominated price with the stars_uzs_rate setting.

    Sets the Post Star sell price to the same rate, disables auto pricing,
    and reprices all "stars" catalog products (count x rate, falling back
    to proportional scaling when the star count cannot be parsed).
    Returns the number of repriced products.
    """
    new_rate = text_service.get_int_setting("stars_uzs_rate", 250)
    if new_rate <= 0:
        return 0
    await text_service.set_setting("post_star_price_uzs", str(new_rate))
    await text_service.set_setting("auto_price_enabled", "0")

    updated = 0
    for product in await product_repo.get_by_category("stars", active_only=False):
        count = _stars_product_count(product)
        if count:
            new_price = count * new_rate
        elif old_rate > 0:
            new_price = max(
                1, round(int(product["price_uzs"]) * new_rate / old_rate)
            )
        else:
            continue
        if new_price != int(product["price_uzs"]):
            await product_repo.update_price(int(product["id"]), new_price)
            updated += 1
    return updated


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
            markup = Decimal(
                self.text_service.get_setting("price_markup_percent", "20")
            )
            surcharge = Decimal(
                self.text_service.get_setting("stars_api_surcharge_uzs", "0")
            )
        except (KeyError, InvalidOperation, ValueError):
            logger.warning("Automatic pricing skipped: invalid price or markup")
            return False

        if not provider_price.is_finite() or provider_price <= 0:
            logger.warning("Automatic pricing skipped: provider price must be positive")
            return False
        if not markup.is_finite() or markup < 0 or markup > 500:
            logger.warning("Automatic pricing skipped: markup must be between 0 and 500")
            return False
        if not surcharge.is_finite() or surcharge < 0 or surcharge > 1_000_000:
            logger.warning(
                "Automatic pricing skipped: Stars surcharge must be between 0 and 1,000,000 UZS"
            )
            return False

        currency = str(result.get("currency", "UZS")).upper()
        if currency not in {"UZS", "SUM"}:
            logger.warning("Automatic pricing skipped: unsupported currency %s", currency)
            return False

        sell_price = math.ceil(
            provider_price * (Decimal(100) + markup) / Decimal(100) + surcharge
        )
        await self.text_service.set_setting("post_star_price_uzs", str(sell_price))
        logger.info(
            "Updated Post Star sell price from provider: cost=%s, markup=%s%%, surcharge=%s UZS, sell=%s UZS",
            provider_price,
            markup,
            surcharge,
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
