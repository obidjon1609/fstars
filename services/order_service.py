import asyncio
from datetime import datetime
import html
import json
import logging
import secrets
import time
from services.flow_checkout import find_orders, outcome
from typing import Any
from aiogram import Bot
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.admin_service import AdminService
from services.apilarim_service import ApilarimService
from services.gifter_service import GifterService, extract_error_code
from services.referral_service import ReferralService


logger = logging.getLogger(__name__)

APILARIM_ORDER_TYPES = frozenset({"apilarim_rent", "apilarim_nft", "apilarim_gift"})


def order_params(order: dict[str, Any]) -> dict[str, Any]:
    raw = order.get("params_json")
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class OrderService:
    def __init__(
        self,
        config: Config,
        order_repo: OrderRepository,
        user_repo: UserRepository,
        gifter_service: GifterService,
        referral_service: ReferralService,
        apilarim_service: ApilarimService | None = None,
        admin_service: AdminService | None = None,
    ) -> None:
        self.config = config
        self.order_repo = order_repo
        self.user_repo = user_repo
        self.gifter_service = gifter_service
        self.referral_service = referral_service
        self.apilarim_service = apilarim_service
        self.admin_service = admin_service
        self.moderation_lock = asyncio.Lock()
        self._background_tasks: set[asyncio.Task[Any]] = set()

    async def _admin_ids(self) -> tuple[int, ...]:
        if self.admin_service is not None:
            return tuple(sorted(await self.admin_service.admin_ids()))
        return self.config.admin_ids

    def _spawn_poll_task(
        self, bot: Bot, order: dict[str, Any], external_id: str
    ) -> None:
        task = asyncio.create_task(
            self._poll_post_stars_status(bot, order, external_id)
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def resume_pending_polls(self, bot: Bot) -> None:
        if self.apilarim_service is not None:
            task = asyncio.create_task(self._watch_apilarim(bot))
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
        pending = await self.order_repo.get_processing_post_stars_orders()
        for order in pending:
            ext_id = str(order.get("external_order_id") or "")
            if ext_id:
                self._spawn_poll_task(bot, order, ext_id)

    async def close(self) -> None:
        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
        self._background_tasks.clear()

    @staticmethod
    def generate_order_uid() -> str:
        date_part = datetime.now().strftime("%Y%m%d")
        rand_part = secrets.token_hex(6).upper()
        return f"ORD-{date_part}-{rand_part}"

    async def execute_post_stars_order(
        self, bot: Bot, order: dict[str, Any]
    ) -> tuple[bool, str]:
        order_uid = order["order_uid"]
        response = await self.gifter_service.create_post_stars_order(
            link=order["target"],
            stars=int(order["quantity"]),
            client_ref=order_uid,
        )
        if not response.get("ok"):
            error_code = extract_error_code(response.get("error"))
            await self.order_repo.update_status(order_uid, "api_failed")
            await self.user_repo.credit_balance(
                int(order["user_id"]), float(order["amount_uzs"])
            )
            await self.user_repo.add_total_spent(
                int(order["user_id"]), -float(order["amount_uzs"])
            )
            await self._notify_user_api_error(bot, order, error_code)
            await self._notify_admins_api_error(bot, order, error_code)
            return False, error_code

        result = response.get("result") or {}
        external_id = str(result.get("id", ""))
        api_status = str(result.get("status", "processing"))

        if api_status == "done":
            await self.order_repo.update_status(
                order_uid, "completed", external_order_id=external_id
            )
            await self.referral_service.award_bonus_for_order(
                bot, int(order["user_id"]), int(order["amount_uzs"])
            )
            try:
                await bot.send_message(
                    int(order["user_id"]),
                    f"{ce('check')} <b>Buyurtma bajarildi!</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"{ce('star')} Postga <b>{order['quantity']}</b> ta stars muvaffaqiyatli yuborildi!",
                    message_effect_id=EFFECT_CELEBRATION,
                )
            except Exception as exc:
                logger.warning("Failed to notify user on done order %s: %s", order_uid, exc)
            return True, "completed"

        await self.order_repo.update_status(
            order_uid, "processing", external_order_id=external_id
        )
        self._spawn_poll_task(bot, order, external_id)
        return True, "processing"

    async def execute_apilarim_order(
        self, bot: Bot, order: dict[str, Any]
    ) -> tuple[bool, str]:
        # The existing payment handlers already charged this order at the retail price.
        # Claim submission once and keep a durable record until a definitive response.
        uid = str(order["order_uid"])
        current = await self.order_repo.get_by_uid(uid)
        if not current or current["order_type"] not in APILARIM_ORDER_TYPES:
            return False, "invalid_order"
        conn = self.order_repo.db.get_connection()
        claimed = await conn.execute("""INSERT OR IGNORE INTO bot_provider_pending(uid,submitted_at)
            SELECT order_uid,unixepoch() FROM orders WHERE order_uid=? AND status='processing'
            AND external_order_id IS NULL""", (uid,))
        if not claimed.rowcount:
            return False, "already_submitted"
        try:
            resp = await self._submit_apilarim(current)
        except Exception:
            logger.warning("Provider response missing for %s", uid)
            return True, "processing"
        return await self._settle_apilarim(bot, current, resp)

    async def _submit_apilarim(self, order):
        order_uid = str(order["order_uid"])
        order_type = order["order_type"]
        params = order_params(order)
        if self.apilarim_service is None:
            return {"ok": False, "code":"API_NOT_CONFIGURED"}
        nft_address = str(params.get("nft_address") or "")
        sale_price = int(order.get("amount_uzs") or 0) or None
        if order_type == "apilarim_rent":
            return await self.apilarim_service.buy_rent(
                nft_address=nft_address or str(order.get("target") or ""),
                days=int(order.get("quantity") or params.get("days") or 1),
                customer_id=f"tg_{int(order['user_id'])}",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )
        elif order_type == "apilarim_gift":
            return await self.apilarim_service.buy_gift(
                username=str(order.get("target") or "").lstrip("@"),
                gift_id=str(params.get("gift_id") or ""),
                comment=str(params.get("comment") or ""),
                anonymous=bool(params.get("anonymous")),
                account="user",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )
        else:
            return await self.apilarim_service.buy_nft(
                nft_address=nft_address or str(order.get("target") or ""),
                wallet_address=str(params.get("wallet_address") or ""),
                username=str(params.get("username") or ""),
                customer_id=f"tg_{int(order['user_id'])}",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )


    async def reconcile_apilarim(self, bot):
        api = self.apilarim_service
        if api is None:
            return
        rows = await (await self.order_repo.db.get_connection().execute(
            """SELECT o.*,p.submitted_at FROM bot_provider_pending p JOIN orders o ON o.order_uid=p.uid
               WHERE o.status='processing' ORDER BY p.submitted_at""")).fetchall()
        missing = {"bot-" + row["order_uid"] for row in rows
                   if not row["external_order_id"] and row["submitted_at"] < time.time()-200}
        discovered = await find_orders(api, missing)
        for row in rows:
            external = row["external_order_id"] or discovered.get("bot-" + row["order_uid"])
            if not external:
                continue
            response = await api.get_order(external)
            if response.get("ok") and outcome(response)[1] == external:
                await self._settle_apilarim(bot, dict(row), response)

    async def _watch_apilarim(self, bot):
        while True:
            try:
                await self.reconcile_apilarim(bot)
            except Exception:
                logger.exception("Failed to check bot orders")
            await asyncio.sleep(45)

    async def _settle_apilarim(self, bot, order, resp):
        order_uid = order["order_uid"]
        order_type = order["order_type"]
        params = order_params(order)
        nft_address = str(params.get("nft_address") or order.get("target") or "")
        state, external_id = outcome(resp)
        if state == "completed" and order_type == "apilarim_rent" and not external_id:
            state = "processing"
        status = "api_failed" if state == "refunded" else state
        async with self.order_repo.db.transaction() as tx:
            changed = await tx.execute("""UPDATE orders SET status=?, external_order_id=coalesce(external_order_id,?)
                WHERE order_uid=? AND status='processing' AND (external_order_id IS NULL OR external_order_id=?)
                AND EXISTS (SELECT 1 FROM bot_provider_pending WHERE uid=?)""",
                (status, external_id or None, order_uid, external_id, order_uid))
            if not changed.rowcount:
                return False, "already_settled"
            if state == "processing":
                await tx.commit()
                return True, state
            await tx.execute("DELETE FROM bot_provider_pending WHERE uid=?", (order_uid,))
            if state == "refunded":
                await tx.execute("""UPDATE users SET balance=balance+?,total_spent=MAX(0,total_spent-?)
                    WHERE user_id=?""", (order["amount_uzs"],order["amount_uzs"],order["user_id"]))
            elif order_type == "apilarim_rent" and params.get("display_to_profile"):
                await tx.execute("INSERT OR IGNORE INTO rental_display VALUES(?,?,?,'pending',?,0)",
                    (order["user_id"],nft_address,external_id,int(time.time())+order["quantity"]*86400))
            await tx.commit()
        if state == "refunded":
            error_code = extract_error_code(resp.get("error") or resp.get("code"), default="api_error")
            await self._notify_apilarim_error(bot, order, error_code)
            return False, error_code
        action_label = "ijaraga olindi" if order_type == "apilarim_rent" else "sotib olindi"
        await self.referral_service.award_bonus_for_order(
            bot, int(order["user_id"]), int(order["amount_uzs"])
        )
        name = html.escape(
            str(
                params.get("nft_name")
                or params.get("gift_title")
                or nft_address
                or order.get("target")
                or ""
            )
        )
        if order_type == "apilarim_gift":
            detail = (
                f"{ce('gift')} {name} sovg‘asi "
                f"{html.escape(str(order['target']))} ga yuborildi."
            )
        else:
            detail = f"{ce('diamond')} {name} {action_label}."
        if order_type == "apilarim_rent" and params.get("display_to_profile") and external_id:
            detail += "\nProfilga ulanish holatini Mening ijaralarim bo‘limida tekshiring."
        try:
            await bot.send_message(
                int(order["user_id"]),
                f"{ce('check')} <b>Buyurtma bajarildi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{detail}",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception as exc:
            logger.warning("Failed to notify user on apilarim order %s: %s", order_uid, exc)
        return True, "completed"

    async def _notify_apilarim_error(
        self, bot: Bot, order: dict[str, Any], error_code: str
    ) -> None:
        error_map = {
            "insufficient_balance": "Tizim balansida mablag‘ yetarli emas.",
            "not_configured": "Xizmat sozlanmagan.",
            "service_unavailable": "Xizmat vaqtincha ishlamayapti.",
            "paid_plan_required": "NFT katalogi pullik tarif talab qiladi.",
            "validation_error": "Yuborilgan ma’lumotlar noto‘g‘ri.",
            "gift_not_found": "Gift topilmadi yoki katalogdan o‘chirilgan.",
            "gift_unavailable": "Bu gift hozir sotib bo‘lmaydi.",
            "recipient_not_found": "Qabul qiluvchi topilmadi.",
        }
        key = str(error_code)
        reason = (
            error_map.get(key)
            or error_map.get(key.lower())
            or error_map.get(key.upper())
            or f"Tizim xatoligi ({html.escape(key)})."
        )
        try:
            await bot.send_message(
                int(order["user_id"]),
                f"{ce('cross')} <b>Buyurtma bajarilmadi</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(str(order['order_uid']))}</code>\n"
                f"{ce('warning')} Sabab: {reason}\n"
                f"{ce('money')} To‘langan summa (<b>{int(order['amount_uzs']):,} so‘m</b>) balansingizga qaytarildi.",
            )
        except Exception as exc:
            logger.warning("Failed to notify user on apilarim error: %s", exc)
        text = (
            f"{ce('alert')} <b>Apilarim API Xatolik!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(str(order['order_uid']))}</code>\n"
            f"{ce('user')} Foydalanuvchi: <code>{order['user_id']}</code>\n"
            f"{ce('cross')} Xato kodi: <code>{html.escape(error_code)}</code>\n"
            f"{ce('money')} Summa foydalanuvchi balansiga qaytarildi."
        )
        for admin_id in await self._admin_ids():
            try:
                await bot.send_message(admin_id, text)
            except Exception:
                pass

    async def _poll_post_stars_status(
        self, bot: Bot, order: dict[str, Any], external_id: str
    ) -> None:
        order_uid = order["order_uid"]
        user_id = int(order["user_id"])
        amount_uzs = int(order["amount_uzs"])
        quantity = int(order["quantity"])

        # 20 * 3s (60s) + 18 * 10s (180s) = ~4 minutes progressive polling
        delays = [3] * 20 + [10] * 18
        for delay in delays:
            await asyncio.sleep(delay)
            resp = await self.gifter_service.get_order_status(external_id)
            if not resp.get("ok"):
                continue
            result = resp.get("result") or {}
            status = str(result.get("status", "processing"))
            if status == "processing":
                continue

            if status == "done":
                await self.order_repo.update_status(order_uid, "completed")
                await self.referral_service.award_bonus_for_order(
                    bot, user_id, amount_uzs
                )
                try:
                    await bot.send_message(
                        user_id,
                        f"{ce('check')} <b>Buyurtma bajarildi!</b>\n\n"
                        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                        f"{ce('star')} Postga <b>{quantity}</b> ta stars muvaffaqiyatli yuborildi!",
                        message_effect_id=EFFECT_CELEBRATION,
                    )
                except Exception as exc:
                    logger.warning("Notify done failed for %s: %s", order_uid, exc)
                return

            if status == "partial":
                await self.order_repo.update_status(order_uid, "partial")
                delivered = int(
                    result.get("sent")
                    if result.get("sent") is not None
                    else (result.get("delivered_stars") or 0)
                )
                refund_ratio = max(0.0, (quantity - delivered) / max(1, quantity))
                refund_uzs = round(amount_uzs * refund_ratio)
                if refund_uzs > 0:
                    await self.user_repo.credit_balance(user_id, float(refund_uzs))
                    await self.user_repo.add_total_spent(user_id, -float(refund_uzs))
                await self.referral_service.award_bonus_for_order(
                    bot, user_id, max(0, amount_uzs - refund_uzs)
                )
                try:
                    await bot.send_message(
                        user_id,
                        f"{ce('warning')} <b>Buyurtma qisman bajarildi</b>\n\n"
                        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                        f"{ce('star')} Yuborildi: <b>{delivered}/{quantity}</b>\n"
                        f"{ce('money')} Qolgan summa (<b>{refund_uzs:,} so‘m</b>) balansingizga qaytarildi.",
                    )
                except Exception as exc:
                    logger.warning("Notify partial failed for %s: %s", order_uid, exc)
                return

            if status == "review":
                await self.order_repo.update_status(order_uid, "review")
                try:
                    await bot.send_message(
                        user_id,
                        f"{ce('hourglass')} <b>Buyurtma tekshiruvda</b>\n\n"
                        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                        "Holat bo‘yicha tez orada xabar beramiz.",
                    )
                except Exception as exc:
                    logger.warning("Notify review failed for %s: %s", order_uid, exc)
                return

            order_err = extract_error_code(result.get("error"), default=status)
            await self.order_repo.update_status(order_uid, "api_failed")
            await self.user_repo.credit_balance(user_id, float(amount_uzs))
            await self.user_repo.add_total_spent(user_id, -float(amount_uzs))
            await self._notify_user_api_error(bot, order, order_err)
            await self._notify_admins_api_error(bot, order, order_err)
            return

        logger.warning("Order %s still processing after polling timeout", order_uid)

    async def _notify_user_api_error(
        self, bot: Bot, order: dict[str, Any], error_code: str
    ) -> None:
        error_map = {
            "invalid_link": "Post havolasi noto‘g‘ri yoki kanal yopiq.",
            "post_not_found": "Post topilmadi.",
            "channel_not_found": "Kanal yoki guruh topilmadi (yopiq kanalga xizmat akkaunti a’zo emas).",
            "reactions_unavailable": "Ushbu postda stars reaksiyalari yoqilmagan.",
            "recipient_not_found": "Qabul qiluvchi topilmadi.",
            "service_out_of_stock": "Hozirda xizmat vaqtincha mavjud emas.",
            "service_unavailable": "Xizmat vaqtincha ishlamayapti.",
            "insufficient_stock": "Hozirda xizmat zaxirasi yetarli emas.",
            "rate_limited": "So‘rovlar limiti oshib ketdi, birozdan so‘ng qayta urining.",
            "insufficient_balance": "Tizim balansida vaqtinchalik cheklov.",
            "not_configured": "API sozlanmagan.",
        }
        reason = error_map.get(
            error_code, f"Tizim xatoligi ({html.escape(error_code)})."
        )
        try:
            await bot.send_message(
                int(order["user_id"]),
                f"{ce('cross')} <b>Buyurtma bajarilmadi</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(str(order['order_uid']))}</code>\n"
                f"{ce('warning')} Sabab: {reason}\n"
                f"{ce('money')} To‘langan summa (<b>{int(order['amount_uzs']):,} so‘m</b>) ichki balansingizga qaytarildi.",
            )
        except Exception as exc:
            logger.warning("Failed to notify user on error: %s", exc)

    async def _notify_admins_api_error(
        self, bot: Bot, order: dict[str, Any], error_code: str
    ) -> None:
        text = (
            f"{ce('alert')} <b>Gifterbot API Xatolik!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(str(order['order_uid']))}</code>\n"
            f"{ce('user')} Foydalanuvchi: <code>{order['user_id']}</code>\n"
            f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
            f"{ce('cross')} Xato kodi: <code>{html.escape(error_code)}</code>\n"
            f"{ce('money')} Summa foydalanuvchi balansiga qaytarildi."
        )
        for admin_id in await self._admin_ids():
            try:
                await bot.send_message(admin_id, text)
            except Exception:
                pass
