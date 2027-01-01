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


def getStarsPrice(text_service: TextService) -> int:
    price = text_service.get_int_setting("stars_price")
    if price <= 0:
        raise ValueError("Stars narxi musbat butun son bo‘lishi kerak.")
    return price


def stars_product_count(product: dict[str, Any]) -> int | None:
    for source in (product.get("api_code"), product.get("title")):
        if not source:
            continue
        match = _STAR_COUNT_RE.search(str(source))
        if match:
            return int(match.group(1))
    return None


async def sync_star_prices(text_service: TextService, product_repo: Any, gift_api=None) -> int:
    """Refresh stored prices for Stars packages from the shared unit price."""
    unit_price = getStarsPrice(text_service)
    updated = 0
    for product in await product_repo.get_by_category("stars", active_only=False):
        count = stars_product_count(product)
        if not count:
            continue
        new_price = count * unit_price
        if new_price != int(product["price_uzs"]):
            await product_repo.update_price(int(product["id"]), new_price)
            updated += 1
    if gift_api is not None:
        catalog = await gift_api.get_gifts()
        if catalog.get("ok"):
            for product in await product_repo.get_by_category("gift", active_only=False):
                count = await catalog_gift_stars(gift_api, product, catalog)
                new_price = count * getStarsPrice(text_service)
                if count and new_price != int(product["price_uzs"]):
                    await product_repo.update_price(int(product["id"]), new_price)
                    updated += 1
    return updated


class PricingService:
    def __init__(
        self,
        gifter_service: GifterService,
        text_service: TextService,
        product_repo: Any | None = None,
        gift_api: Any | None = None,
    ) -> None:
        self.gifter_service = gifter_service
        self.text_service = text_service
        self.product_repo = product_repo
        self.gift_api = gift_api

    async def sync_stars_price(self) -> bool:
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
        # A manual admin edit may have landed during the provider round trip.
        if self.text_service.get_setting("auto_price_enabled", "1") != "1":
            return False
        await self.text_service.set_setting("stars_price", str(sell_price))
        if self.product_repo is not None:
            await sync_star_prices(self.text_service, self.product_repo, self.gift_api)
        logger.info(
            "Updated Stars price from provider: cost=%s, markup=%s%%, "
            "surcharge=%s UZS, sell=%s UZS",
            provider_price,
            markup,
            surcharge,
            sell_price,
        )
        return True

    async def run(self, interval_seconds: int = 300) -> None:
        while True:
            try:
                await self.sync_stars_price()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Automatic Stars price sync failed")
            await asyncio.sleep(interval_seconds)


def gift_units(gift):
    value = gift.get("stars")
    if type(value) in (float, int) and 0 < value <= 1_000_000 and int(value) == value:
        return int(value)
    if isinstance(value, str) and value.isdecimal() and len(value) <= 7 and 0 < int(value) <= 1_000_000:
        return int(value)
    return 0


async def catalog_gift_stars(api, product, catalog=None):
    """Resolve a legacy catalog slug to one real gift, never infer Stars from a UZS price."""
    response = catalog if catalog is not None else await api.get_gifts()
    result = response.get("result") if response.get("ok") else None
    if isinstance(result, dict):
        result = next((result[k] for k in ("gifts", "items", "list") if isinstance(result.get(k), list)), [])
    if not isinstance(result, list):
        return 0
    code = str(product.get("api_code") or "").strip().casefold()
    title = str(product.get("title") or "").strip().casefold()
    if title and not title[0].isalnum():
        title = title.partition(" ")[-1]
    def matches(gift):
        ids = {str(gift.get(k) or "").casefold() for k in ("id", "slug", "gift_id", "code", "name")}
        return (code and code in ids) or (title and title == str(gift.get("title") or "").casefold())
    units = [gift_units(g) for g in result if isinstance(g, dict) and matches(g)
             and g.get("purchasable") is not False and g.get("is_available") is not False]
    return units[0] if len(units) == 1 else 0
