import logging
from aiogram import Bot
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce
from database.repositories import OrderRepository, UserRepository
from services.text_service import TextService


logger = logging.getLogger(__name__)


class ReferralService:
    def __init__(
        self,
        user_repo: UserRepository,
        order_repo: OrderRepository,
        text_service: TextService,
    ) -> None:
        self.user_repo = user_repo
        self.order_repo = order_repo
        self.text_service = text_service

    async def award_bonus_for_order(
        self, bot: Bot, user_id: int, order_amount_uzs: int
    ) -> float:
        if self.text_service.get_setting("ref_enabled", "1") != "1":
            return 0.0

        user = await self.user_repo.get_by_id(user_id)
        if not user or not user.get("referrer_id"):
            return 0.0

        referrer_id = int(user["referrer_id"])
        bonus_type = self.text_service.get_setting("ref_bonus_type", "purchase")
        bonus_amount_setting = self.text_service.get_int_setting("ref_bonus_amount", 5)
        if bonus_amount_setting <= 0:
            return 0.0

        bonus_uzs = 0.0
        if bonus_type == "register":
            claimed_referrer = await self.user_repo.claim_register_bonus(user_id)
            if claimed_referrer is not None:
                referrer_id = claimed_referrer
                bonus_uzs = float(bonus_amount_setting)
        else:
            bonus_uzs = round(order_amount_uzs * (bonus_amount_setting / 100.0), 2)

        if bonus_uzs <= 0:
            return 0.0

        await self.user_repo.credit_balance(referrer_id, bonus_uzs)
        try:
            await bot.send_message(
                referrer_id,
                f"{ce('party')} <b>Hamkorlik bonusi!</b>\n\n"
                f"Taklif qilgan do‘stingizning buyurtmasi tasdiqlandi. "
                f"Hisobingizga <b>{bonus_uzs:,.0f} so‘m</b> qo‘shildi!",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception as exc:
            logger.warning("Failed to notify referrer %s: %s", referrer_id, exc)
        return bonus_uzs
