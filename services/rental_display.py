"""Display consent and per-rental entitlement. No TON Connect links or wallet keys."""
import asyncio
import logging
import time
from datetime import datetime, timezone

log = logging.getLogger(__name__)


def connected(result, user_id):
    if not isinstance(result, dict):
        return False
    telegram = result.get("telegram") or {}
    owner = (telegram.get("id") or telegram.get("user_id")) if isinstance(telegram, dict) else None
    owner = owner or result.get("telegram_id") or result.get("telegram_user_id")
    if owner is not None and str(owner) != str(user_id):
        return False
    if result.get("customer_id") not in (None, "", f"tg_{user_id}"):
        return False
    status = str(result.get("status", "")).lower()
    if result.get("connected") is False or status in {"waiting", "pending", "expired", "revoked", "disconnected", "not_connected"}:
        return False
    return result.get("connected") is True or status in {"confirmed", "connected", "authorized"}


async def linked(api, user_id):
    response = await api.tg_status(f"tg_{user_id}")
    return bool(response.get("ok") and connected(response.get("result"), user_id))


def expiry(item):
    value = item.get("end_date") or item.get("expires_at") or item.get("ends_at")
    try:
        if str(value).isdigit() or type(value) is float:
            ts = int(value)
            return ts // 1000 if ts > 100_000_000_000 else ts
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (ValueError, TypeError, OverflowError):
        return 0


def eligible(item, user_id, now):
    # A connection or an order receipt, by itself, never proves an active lease.
    if not isinstance(item, dict) or item.get("customer_id") != f"tg_{user_id}":
        return False
    status = str(item.get("rental_status") or item.get("status") or "").lower()
    if str(item.get("status") or "").lower() in {"failed","cancelled","canceled","refunded","expired","returned","ended"}:
        return False
    return (status in {"", "active", "rented", "extended", "success"}
            and item.get("active") is not False and expiry(item) > now
            and bool(item.get("nft_address")) and bool(item.get("order_id")))


async def owned(api, user_id, address, order_id=""):
    response = await api.get_my_rentals(f"tg_{user_id}")
    if not response.get("ok"):
        return None
    result = response.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        return None
    matches = [r for r in result["items"]
               if eligible(r, user_id, time.time()) and r["nft_address"] == address
               and (not order_id or str(r["order_id"]) == str(order_id))]
    return matches[0] if len(matches) == 1 else None


async def schedule(db, user_id, address, order_id, days):
    if not address or not order_id:
        return
    await db.get_connection().execute(
        """INSERT OR IGNORE INTO rental_display VALUES(?,?,?,'pending',?,0)""",
        (user_id, address, str(order_id), int(time.time()) + int(days) * 86400))


async def display(db, api, user_id, rental):
    """Take a short database lease so a button and the worker cannot both send display."""
    now = int(time.time())
    if not eligible(rental, user_id, now):
        return "expired"
    key = (user_id, rental["nft_address"], str(rental["order_id"]))
    end = expiry(rental)
    conn = db.get_connection()
    async with db.transaction() as tx:
        await tx.execute("""INSERT INTO rental_display VALUES(?,?,?,'pending',?,0)
            ON CONFLICT(user_id,nft_address,order_id) DO UPDATE SET expires=excluded.expires""",
                         (*key, end))
        if rental.get("displayed") is True:
            await tx.execute("UPDATE rental_display SET state='displayed' WHERE user_id=? AND nft_address=? AND order_id=?", key)
        claimed = await tx.execute("""UPDATE rental_display SET state='pending', retry_at=?
            WHERE user_id=? AND nft_address=? AND order_id=? AND expires>?
            AND state IN ('pending','failed','connect') AND retry_at<=?""", (now+90, *key, now, now))
        if not claimed.rowcount:
            row = await (await tx.execute(
                "SELECT state FROM rental_display WHERE user_id=? AND nft_address=? AND order_id=?", key)).fetchone()
            await tx.commit()
            return row["state"]
        await tx.commit()
    if not await linked(api, user_id):
        status = "connect"
    elif time.time() >= end:
        status = "expired"
    else:
        # Commit the uncertain state before submitting a write. A timeout or restart
        # must only trigger a read of this rental, never a second display request.
        claim = await conn.execute("""UPDATE rental_display SET state='waiting' WHERE user_id=?
            AND nft_address=? AND order_id=? AND state='pending' AND retry_at=? AND expires>?""",
            (*key, now+90, int(time.time())))
        if not claim.rowcount:
            return "waiting"
        status = "waiting"
        try:
            response = await api.tg_display(nft_address=key[1], customer_id=f"tg_{user_id}")
            result = response.get("result") or {}
            if response.get("ok") and isinstance(result, dict):
                if result.get("displayed") is True or result.get("status") == "displayed":
                    status = "displayed"
                elif result.get("status") in {"rejected", "failed"}:
                    status = "failed"
            elif response.get("httpStatus") in {400,401,402,403,404,422,429}:
                status = "failed"
        except Exception:
            log.warning("Display response unknown, checking rental status")
        if time.time() >= end:
            status = "expired"
    await conn.execute("""UPDATE rental_display SET state=?, retry_at=? WHERE user_id=? AND nft_address=?
                         AND order_id=? AND state IN ('pending','waiting') AND retry_at=?""",
                       (status, now + {"failed":300, "waiting":30}.get(status, 0), *key, now+90))
    return status


async def expire(db, now):
    # Drop only this lease's entitlement. Disconnecting an entire account can break other rentals.
    await db.get_connection().execute(
        "UPDATE rental_display SET state='expired' WHERE state!='expired' AND expires<=?", (now,))


async def refresh(db, api):
    conn = db.get_connection()
    now = int(time.time())
    await expire(db, now)
    rows = await (await conn.execute(
        """SELECT * FROM rental_display WHERE state IN ('pending','connect','waiting','failed')
           AND retry_at<=? AND expires>? ORDER BY retry_at LIMIT 25""", (now, now))).fetchall()
    for row in rows:
        key = (row["user_id"], row["nft_address"], row["order_id"])
        rental = await owned(api, *key)
        if not rental or (row["state"] == "waiting" and rental.get("displayed") is not True):
            await conn.execute("""UPDATE rental_display SET retry_at=?
                    WHERE user_id=? AND nft_address=? AND order_id=? AND retry_at<=?""", (now+60, *key, now))
            continue
        await display(db, api, row["user_id"], rental)


async def run(db, api):
    from services.flow_checkout import reconcile

    async def loop(operation, seconds):
        while True:
            try:
                await operation(db, api)
            except Exception:
                log.exception("Unable to refresh %s", operation.__name__)
            await asyncio.sleep(seconds)

    await asyncio.gather(loop(reconcile, 45), loop(refresh, 15))
