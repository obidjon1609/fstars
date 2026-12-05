import asyncio
from dataclasses import asdict, dataclass
import html
import logging
import re
import time
from typing import Any
import aiohttp


logger = logging.getLogger(__name__)

FRAGMENT_BASE = "https://fragment.com"

_COLLECTION_RE = re.compile(
    r'data-value="([^"]+)"[^>]*>.*?'
    r'(?:<img[^>]+src="([^"]+)"[^>]*>.*?)?'
    r'tm-main-filters-name">([^<]+)<',
    re.S,
)
_GIFT_CARD_RE = re.compile(
    r'<a\s+href="(/gift/([^"?]+)[^"]*)"[^>]*class="[^"]*tm-grid-item[^"]*"[^>]*>(.*?)</a>',
    re.S,
)
_ROW_RE = re.compile(
    r'<tr[^>]*class="[^"]*tm-row-selectable[^"]*"[^>]*>(.*?)</tr>',
    re.S,
)
_TON_PRICE_RE = re.compile(r'icon-ton"[^>]*>([\d,\.]+)<')
_VAL_RE = re.compile(r'tm-value"[^>]*>([^<]+)<')
_HREF_RE = re.compile(r'href="(/(?:username|number)/[^"?]+)"')
_IMG_RE = re.compile(r'<img[^>]+src="([^"]+)"')
_ITEM_NAME_RE = re.compile(r'class="item-name">([^<]+)<')
_ITEM_NUM_RE = re.compile(r'class="item-num">([^<]+)<')


@dataclass(frozen=True)
class FragmentItem:
    id: str
    category: str  # "gifts" | "usernames" | "numbers" | "rent"
    title: str
    subtitle: str
    price_ton: float
    price_label: str
    url: str
    image_url: str | None = None
    collection: str | None = None


@dataclass(frozen=True)
class FragmentCollection:
    slug: str
    name: str
    image_url: str | None = None


def _parse_ton(raw: str) -> float:
    cleaned = raw.replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def parse_gift_collections(raw_html: str) -> list[FragmentCollection]:
    collections: list[FragmentCollection] = []
    seen: set[str] = set()
    for slug, img, name in _COLLECTION_RE.findall(raw_html):
        slug = slug.strip()
        if not slug or slug == "all" or slug in seen:
            continue
        seen.add(slug)
        img_url = (
            img if img.startswith("http") else f"{FRAGMENT_BASE}{img}"
        ) if img else None
        collections.append(
            FragmentCollection(
                slug=slug,
                name=html.unescape(name.strip()),
                image_url=img_url,
            )
        )
    return collections


def parse_gifts_html(
    raw_html: str, collection_slug: str | None = None
) -> list[FragmentItem]:
    items: list[FragmentItem] = []
    seen: set[str] = set()
    for href, slug_id, block in _GIFT_CARD_RE.findall(raw_html):
        if slug_id in seen:
            continue
        seen.add(slug_id)
        name_m = _ITEM_NAME_RE.search(block)
        num_m = _ITEM_NUM_RE.search(block)
        price_m = _TON_PRICE_RE.search(block)
        img_m = _IMG_RE.search(block)
        name = html.unescape(name_m.group(1).strip()) if name_m else slug_id
        num = html.unescape(num_m.group(1).strip()) if num_m else ""
        title = f"{name} {num}".strip()
        price_ton = _parse_ton(price_m.group(1)) if price_m else 0.0
        col_slug = collection_slug or slug_id.split("-", 1)[0]
        img_url = img_m.group(1) if img_m else None
        if img_url and not img_url.startswith("http"):
            img_url = f"{FRAGMENT_BASE}{img_url}"
        items.append(
            FragmentItem(
                id=f"gift:{slug_id}",
                category="gifts",
                title=title,
                subtitle=f"Gift • {col_slug}",
                price_ton=price_ton,
                price_label=f"{price_ton:g} TON",
                url=f"{FRAGMENT_BASE}{href.split('?', 1)[0]}",
                image_url=img_url,
                collection=col_slug,
            )
        )
    return items


def parse_table_items_html(
    raw_html: str, category: str
) -> list[FragmentItem]:
    items: list[FragmentItem] = []
    seen: set[str] = set()
    for row in _ROW_RE.findall(raw_html):
        href_m = _HREF_RE.search(row)
        val_m = _VAL_RE.search(row)
        price_m = _TON_PRICE_RE.search(row)
        if not href_m or not val_m:
            continue
        href = href_m.group(1)
        if href in seen:
            continue
        seen.add(href)
        title = html.unescape(val_m.group(1).strip())
        price_ton = _parse_ton(price_m.group(1)) if price_m else 0.0
        subtitle = (
            "Telegram Username NFT"
            if category == "usernames"
            else "Anonymous +888 Number NFT"
        )
        items.append(
            FragmentItem(
                id=f"{category}:{href}",
                category=category,
                title=title,
                subtitle=subtitle,
                price_ton=price_ton,
                price_label=f"{price_ton:g} TON",
                url=f"{FRAGMENT_BASE}{href}",
            )
        )
    return items


class FragmentService:
    def __init__(self, cache_ttl_seconds: int = 300) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self._session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()
        self._last_fetch: float = 0.0
        self._items: list[FragmentItem] = []
        self._collections: list[FragmentCollection] = []
        self._collection_cache: dict[str, tuple[float, list[FragmentItem]]] = {}

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                timeout=aiohttp.ClientTimeout(total=20),
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _fetch_text(self, url: str) -> str:
        session = await self._get_session()
        async with session.get(url) as resp:
            resp.raise_for_status()
            return await resp.text()

    async def refresh(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._items and (now - self._last_fetch) < self.cache_ttl_seconds:
            return
        async with self._lock:
            now = time.monotonic()
            if not force and self._items and (now - self._last_fetch) < self.cache_ttl_seconds:
                return
            try:
                gifts_html, usernames_html, numbers_html = await asyncio.gather(
                    self._fetch_text(f"{FRAGMENT_BASE}/gifts?filter=sale"),
                    self._fetch_text(f"{FRAGMENT_BASE}/?filter=sale"),
                    self._fetch_text(f"{FRAGMENT_BASE}/numbers?filter=sale"),
                )
                collections = parse_gift_collections(gifts_html)
                gifts = parse_gifts_html(gifts_html)
                usernames = parse_table_items_html(usernames_html, "usernames")
                numbers = parse_table_items_html(numbers_html, "numbers")
                self._collections = collections
                self._items = [*gifts, *usernames, *numbers]
                self._last_fetch = time.monotonic()
                logger.info(
                    "Refreshed Fragment catalog: gifts=%d, usernames=%d, numbers=%d, collections=%d",
                    len(gifts),
                    len(usernames),
                    len(numbers),
                    len(collections),
                )
            except Exception as exc:
                logger.warning("Failed to refresh Fragment catalog: %s", exc)

    async def get_collections(self) -> list[dict[str, Any]]:
        await self.refresh()
        return [asdict(c) for c in self._collections]

    async def get_collection_gifts(self, collection: str) -> list[FragmentItem]:
        now = time.monotonic()
        cached = self._collection_cache.get(collection)
        if cached and (now - cached[0]) < self.cache_ttl_seconds:
            return cached[1]
        try:
            raw_html = await self._fetch_text(
                f"{FRAGMENT_BASE}/gifts/{collection}?filter=sale"
            )
            parsed = parse_gifts_html(raw_html, collection_slug=collection)
            self._collection_cache[collection] = (time.monotonic(), parsed)
            return parsed
        except Exception as exc:
            logger.warning("Failed to fetch Fragment collection %s: %s", collection, exc)
            return cached[1] if cached else []

    async def query_items(
        self,
        category: str = "all",
        collection: str | None = None,
        search: str = "",
        sort: str = "default",
        limit: int = 60,
        offset: int = 0,
        extra_items: list[FragmentItem] | None = None,
    ) -> dict[str, Any]:
        await self.refresh()
        if category == "gifts" and collection and collection != "all":
            pool = list(await self.get_collection_gifts(collection))
        else:
            pool = list(self._items)
            if extra_items:
                pool = [*extra_items, *pool]

        counts = {
            "all": len(self._items) + (len(extra_items) if extra_items else 0),
            "gifts": sum(1 for i in self._items if i.category == "gifts"),
            "usernames": sum(1 for i in self._items if i.category == "usernames"),
            "numbers": sum(1 for i in self._items if i.category == "numbers"),
            "rent": len(extra_items) if extra_items else 0,
        }

        if category != "all":
            pool = [i for i in pool if i.category == category]
        if search:
            q = search.lower().strip()
            pool = [
                i
                for i in pool
                if q in i.title.lower()
                or q in i.subtitle.lower()
                or (i.collection and q in i.collection.lower())
            ]
        if sort == "price_asc":
            pool.sort(key=lambda i: i.price_ton)
        elif sort == "price_desc":
            pool.sort(key=lambda i: i.price_ton, reverse=True)

        total = len(pool)
        sliced = [asdict(i) for i in pool[offset : offset + limit]]
        return {
            "ok": True,
            "total": total,
            "counts": counts,
            "collections": [asdict(c) for c in self._collections],
            "items": sliced,
        }
