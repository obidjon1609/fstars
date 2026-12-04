import asyncio
from datetime import datetime
import logging
import secrets
from typing import Any
from aiogram import Bot
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.gifter_service import GifterService
from services.referral_service import ReferralService


logger = logging.getLogger(__name__)


class OrderService:
    def __init__(
        self,
        config: Config,
        order_repo: OrderRepository,
        user_repo: UserRepository,
        gifter_service: GifterService,
        referral_service: ReferralService,
    ) -> None:
        self.config = config
        self.order_repo = order_repo
        self.user_repo = user_repo
        self.gifter_service = gifter_service
        self.referral_service = referral_service
        self.moderation_lock = asyncio.Lock()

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
            error_code = str(response.get("error", "unknown_error"))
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
                    f"✅ <b>Buyurtma bajarildi!</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\n⭐ Postga <b>{order['quantity']}</b> ta stars muvaffaqiyatli yuborildi!",
                )
            except Exception as exc:
                logger.warning("Failed to notify user on done order %s: %s", order_uid, exc)
            return True, "completed"

        await self.order_repo.update_status(
            order_uid, "processing", external_order_id=external_id
        )
        asyncio.create_task(
            self._poll_post_stars_status(bot, order, external_id)
        )
        return True, "processing"

    async def _poll_post_stars_status(
        self, bot: Bot, order: dict[str, Any], external_id: str
    ) -> None:
        order_uid = order["order_uid"]
        user_id = int(order["user_id"])
        amount_uzs = int(order["amount_uzs"])
        quantity = int(order["quantity"])

        for _ in range(40):
            await asyncio.sleep(3)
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
                        f"✅ <b>Buyurtma bajarildi!</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\n⭐ Postga <b>{quantity}</b> ta stars muvaffaqiyatli yuborildi!",
                    )
                except Exception as exc:
                    logger.warning("Notify done failed for %s: %s", order_uid, exc)
                return

            if status == "partial":
                await self.order_repo.update_status(order_uid, "partial")
                delivered = int(result.get("delivered_stars", 0) or 0)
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
                        f"⚠️ <b>Buyurtma qisman bajarildi</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\n⭐ Yuborildi: <b>{delivered}/{quantity}</b>\n💰 Qolgan summa (<b>{refund_uzs:,} so‘m</b>) balansingizga qaytarildi.",
                    )
                except Exception as exc:
                    logger.warning("Notify partial failed for %s: %s", order_uid, exc)
                return

            if status == "review":
                await self.order_repo.update_status(order_uid, "review")
                try:
                    await bot.send_message(
                        user_id,
                        f"⏳ <b>Buyurtma tekshiruvda</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\nHolat bo‘yicha tez orada xabar beramiz.",
                    )
                except Exception as exc:
                    logger.warning("Notify review failed for %s: %s", order_uid, exc)
                return

            await self.order_repo.update_status(order_uid, "api_failed")
            await self.user_repo.credit_balance(user_id, float(amount_uzs))
            await self.user_repo.add_total_spent(user_id, -float(amount_uzs))
            await self._notify_user_api_error(bot, order, status)
            await self._notify_admins_api_error(bot, order, status)
            return

    async def _notify_user_api_error(
        self, bot: Bot, order: dict[str, Any], error_code: str
    ) -> None:
        error_map = {
            "invalid_link": "Post havolasi noto‘g‘ri yoki kanal yopiq.",
            "reactions_unavailable": "Ushbu postda stars reaksiyalari yoqilmagan.",
            "service_out_of_stock": "Hozirda xizmat vaqtincha mavjud emas.",
            "rate_limited": "So‘rovlar limiti oshib ketdi, birozdan so‘ng qayta urining.",
            "insufficient_balance": "Tizim balansida vaqtinchalik cheklov.",
        }
        reason = error_map.get(error_code, f"Tizim xatoligi ({error_code}).")
        try:
            await bot.send_message(
                int(order["user_id"]),
                f"❌ <b>Buyurtma bajarilmadi</b>\n\n🆔 Buyurtma: <code>{order['order_uid']}</code>\n📌 Sabab: {reason}\n💰 To‘langan summa (<b>{int(order['amount_uzs']):,} so‘m</b>) ichki balansingizga qaytarildi.",
            )
        except Exception as exc:
            logger.warning("Failed to notify user on error: %s", exc)

    async def _notify_admins_api_error(
        self, bot: Bot, order: dict[str, Any], error_code: str
    ) -> None:
        text = (
            f"🚨 <b>Gifterbot API Xatolik!</b>\n\n"
            f"🆔 Buyurtma: <code>{order['order_uid']}</code>\n"
            f"👤 Foydalanuvchi: <code>{order['user_id']}</code>\n"
            f"🔗 Manzil: {order['target']}\n"
            f"❌ Xato kodi: <code>{error_code}</code>\n"
            f"💰 Summa foydalanuvchi balansiga qaytarildi."
        )
        for admin_id in self.config.admin_ids:
            try:
                await bot.send_message(admin_id, text)
            except Exception:
                pass
