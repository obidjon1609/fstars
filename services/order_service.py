import asyncio
from datetime import datetime
import html
import json
import logging
import os
import secrets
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
        if os.getenv("VERCEL"):
            return  # serverless: the cron tick finalizes processing orders
        task = asyncio.create_task(
            self._poll_post_stars_status(bot, order, external_id)
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def check_pending_orders(self, bot: Bot) -> int:
        """Single pass over processing post-stars orders (called by cron)."""
        pending = await self.order_repo.get_processing_post_stars_orders()
        finished = 0
        for order in pending:
            ext_id = str(order.get("external_order_id") or "")
            if not ext_id:
                continue
            try:
                if await self._check_post_stars_once(bot, order, ext_id):
                    finished += 1
            except Exception:
                logger.exception("Pending order check failed: %s", order.get("order_uid"))
        return finished

    async def resume_pending_polls(self, bot: Bot) -> None:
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
        order_uid = str(order["order_uid"])
        order_type = str(order["order_type"])
        params = order_params(order)
        if self.apilarim_service is None:
            await self.order_repo.update_status(order_uid, "api_failed")
            await self._refund_order(order)
            return False, "not_configured"

        nft_address = str(params.get("nft_address") or "")
        sale_price = int(order.get("amount_uzs") or 0) or None
        if order_type == "apilarim_rent":
            resp = await self.apilarim_service.buy_rent(
                nft_address=nft_address or str(order.get("target") or ""),
                days=int(order.get("quantity") or params.get("days") or 1),
                customer_id=f"tg_{int(order['user_id'])}",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )
            action_label = "ijaraga olindi"
        elif order_type == "apilarim_gift":
            resp = await self.apilarim_service.buy_gift(
                username=str(order.get("target") or "").lstrip("@"),
                gift_id=str(params.get("gift_id") or ""),
                comment=str(params.get("comment") or ""),
                anonymous=bool(params.get("anonymous")),
                account="user",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )
            action_label = "hadya qilindi"
        else:
            resp = await self.apilarim_service.buy_nft(
                nft_address=nft_address or str(order.get("target") or ""),
                wallet_address=str(params.get("wallet_address") or ""),
                username=str(params.get("username") or ""),
                customer_id=f"tg_{int(order['user_id'])}",
                sale_price_uzs=sale_price,
                idempotency_key=f"bot-{order_uid}",
            )
            action_label = "sotib olindi"

        if not resp.get("ok"):
            error_code = extract_error_code(
                resp.get("error") or resp.get("code"), default="api_error"
            )
            await self.order_repo.update_status(order_uid, "api_failed")
            await self._refund_order(order)
            await self._notify_apilarim_error(bot, order, error_code)
            return False, error_code

        result = resp.get("result") or {}
        external_id = str(result.get("id") or result.get("order_id") or "")
        await self.order_repo.update_status(
            order_uid, "completed", external_order_id=external_id or None
        )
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
        if order_type == "apilarim_rent" and params.get("display_to_profile"):
            detail += "\n" + await self._display_rent_to_profile(bot, order, params)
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

    async def _display_rent_to_profile(
        self, bot: Bot, order: dict[str, Any], params: dict[str, Any]
    ) -> str:
        user_id = int(order["user_id"])
        nft_address = str(params.get("nft_address") or order.get("target") or "")
        tc_link = str(params.get("tc_account_link") or "")
        display_ok = False
        if self.apilarim_service is not None and nft_address:
            try:
                resp = await self.apilarim_service.tg_display(
                    nft_address=nft_address, customer_id=f"tg_{user_id}"
                )
                display_ok = bool(isinstance(resp, dict) and resp.get("ok"))
            except Exception as exc:
                logger.warning(
                    "Rent display failed for order %s: %s",
                    order.get("order_uid"),
                    exc,
                )
        await self._notify_admins_rent_display(bot, order, nft_address, tc_link)
        if display_ok:
            return f"{ce('check')} NFT profilingizga chiqarildi."
        return f"{ce('hourglass')} Profilga chiqarish so‘rovi adminlarga yuborildi."

    async def _notify_admins_rent_display(
        self,
        bot: Bot,
        order: dict[str, Any],
        nft_address: str,
        tc_link: str,
    ) -> None:
        text = (
            f"{ce('gift')} <b>NFT profilga chiqarish so‘rovi</b>\n\n"
            f"{ce('user')} Foydalanuvchi: <code>{order['user_id']}</code>\n"
            f"{ce('card')} NFT manzil: <code>{html.escape(str(nft_address))}</code>\n"
            f"tc havola: <code>{html.escape(str(tc_link))}</code>"
        )
        for admin_id in await self._admin_ids():
            try:
                await bot.send_message(admin_id, text)
            except Exception:
                pass

    async def _refund_order(self, order: dict[str, Any]) -> None:
        await self.user_repo.credit_balance(
            int(order["user_id"]), float(order["amount_uzs"])
        )
        await self.user_repo.add_total_spent(
            int(order["user_id"]), -float(order["amount_uzs"])
        )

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

    async def _check_post_stars_once(
        self, bot: Bot, order: dict[str, Any], external_id: str
    ) -> bool:
        """One status check. True when the order reached a final state."""
        order_uid = order["order_uid"]
        user_id = int(order["user_id"])
        amount_uzs = int(order["amount_uzs"])
        quantity = int(order["quantity"])
        fresh = await self.order_repo.get_by_uid(order_uid)
        if fresh is None or fresh.get("status") != "processing":
            return True
        resp = await self.gifter_service.get_order_status(external_id)
        if not resp.get("ok"):
            return False
        result = resp.get("result") or {}
        status = str(result.get("status", "processing"))
        if status == "processing":
            return False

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
            return True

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
            return True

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
            return True

        order_err = extract_error_code(result.get("error"), default=status)
        await self.order_repo.update_status(order_uid, "api_failed")
        await self.user_repo.credit_balance(user_id, float(amount_uzs))
        await self.user_repo.add_total_spent(user_id, -float(amount_uzs))
        await self._notify_user_api_error(bot, order, order_err)
        await self._notify_admins_api_error(bot, order, order_err)
        return True

    async def _poll_post_stars_status(
        self, bot: Bot, order: dict[str, Any], external_id: str
    ) -> None:
        order_uid = order["order_uid"]
        # 20 * 3s (60s) + 18 * 10s (180s) = ~4 minutes progressive polling
        delays = [3] * 20 + [10] * 18
        for delay in delays:
            await asyncio.sleep(delay)
            if await self._check_post_stars_once(bot, order, external_id):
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
