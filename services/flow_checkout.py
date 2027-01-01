"""Local UZS settlement. Provider wallet and retail wallet are separate."""
import json
import logging
import time
from uuid import uuid4


log = logging.getLogger(__name__)
SUCCESS = {"active", "success", "completed", "done", "delivered", "rented", "extended"}
FAILED = {"failed", "rejected", "cancelled", "canceled", "api_failed", "refunded", "declined"}
LABELS = {"stars": "Telegram Stars", "premium": "Telegram Premium", "gift": "Gift",
          "nft": "NFT Gift", "nft_rent": "NFT ijara", "rent_extend": "Ijarani uzaytirish"}


def outcome(data):
    result = data.get("result")
    result = result if isinstance(result, dict) else {}
    order = result.get("order")
    order = order if isinstance(order, dict) else {}
    states = {str(item["status"]).lower().strip() for item in (order, result) if item.get("status")}
    external = str(order.get("order_id") or result.get("order_id") or order.get("id") or result.get("id") or "")
    if states and states <= FAILED:
        return "refunded", external
    http = data.get("httpStatus") or 0
    if data.get("ok") and states and states <= SUCCESS and http < 400:
        return "completed", external
    if not data.get("ok") and not external and not states and (
        http in {400, 401, 402, 403, 404, 422, 429} or data.get("code") == "API_NOT_CONFIGURED"
    ):
        return "refunded", ""
    return "processing", external


async def reserve(db, user, key, kind, amount, params):
    """Commit a hold and its order together, before any provider write."""
    from webapp.schemas import ApiError
    if type(amount) is not int or not 0 < amount <= 1_000_000_000_000:
        raise ApiError("INVALID_PRICE", "Narx tasdiqlanmadi.", status=409)
    if not isinstance(key, str) or not 1 <= len(key) <= 128:
        raise ApiError("INVALID_KEY", "Buyurtma kaliti noto‘g‘ri.")
    signature = json.dumps([kind, params], sort_keys=True, ensure_ascii=False)
    uid = "FW" + uuid4().hex
    async with db.transaction() as conn:
        existing = await (await conn.execute(
            """SELECT p.*,o.amount_uzs FROM flow_payments p JOIN orders o ON p.uid=o.order_uid
               WHERE p.user_id=? AND request_key=?""", (user, key)
        )).fetchone()
        if existing:
            if existing["signature"] != signature or existing["amount_uzs"] != amount:
                raise ApiError("KEY_REUSED", "Bu kalit boshqa buyurtmaga tegishli.", status=409)
            return existing["uid"], False
        duplicate = await (await conn.execute(
            "SELECT uid FROM flow_payments WHERE user_id=? AND state='processing' AND signature=?",
            (user, signature))).fetchone()
        if duplicate:
            raise ApiError("STILL_PENDING", "Oldingi buyurtma tekshirilmoqda. Kabinetni oching.", status=409)
        changed = await conn.execute(
            "UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?", (amount, user, amount))
        if changed.rowcount != 1:
            raise ApiError("INSUFFICIENT_BALANCE", "FStars balansingiz yetarli emas.", status=402)
        target = params.get("username") or params.get("nft_address") or params.get("wallet_address")
        quantity = params.get("amount") or params.get("duration") or params.get("days") or 1
        await conn.execute(
            """INSERT INTO orders(order_uid,user_id,order_type,target,quantity,amount_uzs,
                   payment_method,status,item_title,params_json)
               VALUES (?,?,?,?,?,?,'balance','processing',?,?)""",
            (uid, user, kind, target, quantity, amount, LABELS[kind], json.dumps(params)))
        await conn.execute("INSERT INTO flow_payments VALUES(?,?,?,?,'processing',NULL,?)",
                           (uid, user, key, signature, int(time.time())))
        await conn.commit()
    return uid, True


async def settle(db, uid, state, external):
    """Only the first terminal transition may capture or release the hold."""
    if state not in {"refunded", "processing", "completed"}:
        raise ValueError(state)
    async with db.transaction() as conn:
        row = await (await conn.execute(
            """SELECT o.* FROM flow_payments p JOIN orders o ON p.uid=o.order_uid
               WHERE p.uid=? AND p.state='processing' AND o.status='processing'""", (uid,))).fetchone()
        if not row:
            return
        old_id = row["external_order_id"]
        if old_id and external and old_id != external:
            return
        external = old_id or external or None
        await conn.execute("UPDATE flow_payments SET state=?,provider_id=? WHERE uid=?", (state, external, uid))
        await conn.execute("UPDATE orders SET status=?,external_order_id=? WHERE order_uid=?", (state, external, uid))
        if row["order_type"] == "nft_rent" and external:
            if state == "refunded":
                await conn.execute(
                    "DELETE FROM rental_display WHERE user_id=? AND nft_address=? AND order_id=?",
                    (row["user_id"], row["target"], external))
            else:
                await conn.execute(
                    "INSERT OR IGNORE INTO rental_display VALUES(?,?,?,'pending',?,0)",
                    (row["user_id"], row["target"], external, int(time.time()) + row["quantity"]*86400))
        if row["order_type"] == "rent_extend" and state == "completed":
            original = json.loads(row["params_json"])["order_id"]
            await conn.execute("""UPDATE rental_display SET state='pending',retry_at=0,
                             expires=expires+? WHERE user_id=? AND nft_address=? AND order_id=?""",
                             (row["quantity"]*86400, row["user_id"], row["target"], original))
        if state != "processing":
            field = "balance" if state == "refunded" else "total_spent"
            await conn.execute(f"UPDATE users SET {field}={field}+? WHERE user_id=?",
                               (row["amount_uzs"], row["user_id"]))
        await conn.commit()


async def checkout(db, user, key, kind, price, method, **params):
    from webapp.schemas import ApiError
    # Legacy clients do not supply keys. New clients reuse a key on transport retries.
    uid, fresh = await reserve(db, user, key or uuid4().hex, kind, price, params)
    if fresh:
        try:
            data = await method(**params, sale_price_uzs=price, idempotency_key=uid)
            state, external = outcome(data)
        except Exception:
            # Submission may already have succeeded. Never resend or refund on uncertainty.
            log.warning("Unconfirmed provider response for %s", uid)
            state, external = "processing", ""
        await settle(db, uid, state, external)
    row = await (await db.get_connection().execute(
        """SELECT p.state,p.provider_id,u.balance FROM flow_payments p
           JOIN users u ON u.user_id=p.user_id WHERE p.uid=?""", (uid,))).fetchone()
    if row["state"] == "refunded":
        raise ApiError("PURCHASE_REJECTED", "Buyurtma rad etildi. Pul balansga qaytarildi.", status=409)
    # No provider balances, raw account data or wholesale charges in the buyer response.
    return {"ok": True, "replayed": not fresh, "result": {
        "order_id": row["provider_id"] or uid, "local_order_id": uid,
        "status": row["state"], "customer_sale_price_uzs": price,
        "balance_uzs": row["balance"]}}


async def find_orders(api, keys):
    """Resolve only unique request keys. Do not infer matches from a recipient or a price."""
    if not keys:
        return {}
    response = await api.get_orders(100)
    orders = response.get("result") if response.get("ok") else None
    if isinstance(orders, dict):
        orders = orders.get("items")
    found = {}
    for order in orders if isinstance(orders, list) else []:
        if not isinstance(order, dict):
            continue
        key = str(order.get("idempotency_key") or "")
        if key in keys and order.get("order_id"):
            found.setdefault(key, set()).add(str(order["order_id"]))
    return {key: next(iter(ids)) for key, ids in found.items() if len(ids) == 1}


async def reconcile(db, api):
    # A disconnected write can be matched only by its unique server-side request key.
    rows = await (await db.get_connection().execute(
        "SELECT * FROM flow_payments WHERE state='processing' ORDER BY created_at"
    )).fetchall()
    missing = {row["uid"] for row in rows if not row["provider_id"] and row["created_at"] < time.time()-200}
    discovered = await find_orders(api, missing)
    for uid, external in discovered.items():
        await settle(db, uid, "processing", external)
    for row in rows:
        if not row["provider_id"]:
            continue
        result = await api.get_order(row["provider_id"])
        if not result.get("ok"):
            continue
        state, external = outcome(result)
        if external == row["provider_id"] and state != "processing":
            await settle(db, row["uid"], state, external)
