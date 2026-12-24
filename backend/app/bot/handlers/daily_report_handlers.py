"""Authenticated interaction with the owner's most recent confirmed summary."""
from __future__ import annotations

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from app.bot.daily_report import (
    DailyReportAction, DailyReportView, daily_report_keyboard,
    decode_daily_callback, render_daily_caption,
)
from app.bot.handlers.start_handlers import cmd_referral_invite, router
from app.bot.keyboards import _webapp_url
from app.core.database_core import get_session_factory
from app.crud.daily_reporting_projection import read_prior_verified_sources
from app.identity.notification_channel import (
    NotificationChannelError, resolve_telegram_notification_channel,
)
from app.schemas.notification_preferences_schemas import NotificationPreferenceUpdate
from app.services.bot_account_service import get_user_by_telegram_subject
from app.crud.notification_crud import locked_preference, locked_report
from app.services.daily_report_delivery import report_facts
from app.services.notification_preferences_service import update_notification_preferences


async def handle_daily_report_callback(query: CallbackQuery) -> None:
    message = query.message
    ref = decode_daily_callback(query.data)
    if (
        ref is None or not isinstance(message, Message)
        or message.chat.type != "private" or message.chat.id != query.from_user.id
        or message.message_id <= 0
        or (ref.message_id is not None and ref.message_id != message.message_id)
    ):
        await query.answer()
        return

    # Commit any preference mutation before reflecting it in Telegram. The
    # authoritative webhook receipt transaction stays independent.
    caption = None
    keyboard = None
    delegate_invite = False
    async with get_session_factory().begin() as db:
        owner = await get_user_by_telegram_subject(db, tg_id=query.from_user.id)
        if owner is not None and owner.is_active:
            gid = int(owner.global_id)
            preference = await locked_preference(db, gid)
            state = await locked_report(db, gid)
            try:
                channel = await resolve_telegram_notification_channel(db, global_id=gid)
            except NotificationChannelError:
                channel = None
            if (
                preference is not None and preference.language is not None
                and state is not None and state.delivery_status == "sent"
                and channel is not None and channel.tg_id == message.chat.id
                and state.telegram_chat_id == message.chat.id
                and state.telegram_message_id == message.message_id
                and state.period_end == ref.period_end
                and state.period_start is not None
            ):
                if ref.action == DailyReportAction.INVITE:
                    delegate_invite = True
                else:
                    view = DailyReportView.SUMMARY
                    if ref.action == DailyReportAction.ENERGY:
                        view = DailyReportView.ENERGY
                    elif ref.action == DailyReportAction.REFERRALS:
                        view = DailyReportView.REFERRALS
                    # Stale buttons display the current authoritative state
                    # rather than overwriting a newer application preference.
                    if (
                        ref.revision == preference.revision
                        and ref.action in {
                            DailyReportAction.NOTIFICATIONS_OFF,
                            DailyReportAction.NOTIFICATIONS_ON,
                        }
                    ):
                        updated = await update_notification_preferences(
                            db, global_id=gid,
                            update=NotificationPreferenceUpdate(
                                expected_revision=ref.revision,
                                enabled=ref.action == DailyReportAction.NOTIFICATIONS_ON,
                            ),
                        )
                        enabled, revision = updated.enabled, updated.revision
                    else:
                        enabled, revision = preference.enabled, preference.revision
                    facts = report_facts(
                        period_start=state.period_start, period_end=ref.period_end,
                        sources=read_prior_verified_sources(state),
                    )
                    caption = render_daily_caption(facts, language=preference.language, view=view)
                    keyboard = daily_report_keyboard(
                        language=preference.language, period_end=ref.period_end,
                        enabled=enabled, revision=revision, app_url=_webapp_url("/"),
                        view=view, message_id=message.message_id,
                    )
    if delegate_invite:
        # Explicit user action: the established private account-bound invite
        # path already validates the subject and produces a forwardable card.
        await cmd_referral_invite(query)
        return
    await query.answer()
    if caption is not None and keyboard is not None:
        try:
            await message.edit_caption(caption=caption, reply_markup=keyboard, parse_mode=None)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise


def register_daily_report_callback() -> None:
    """Attach only the report callback to the existing entry router."""
    router.callback_query.register(handle_daily_report_callback, F.data.startswith("efhc:daily:1:"))
