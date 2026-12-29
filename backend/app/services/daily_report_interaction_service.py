(
    'Authorize and resolve an interaction with the current confirmed '
    'daily report.'
)

from __future__ import annotations

from dataclasses import dataclass

from app.bot.daily_report import (
    DailyCallbackRef,
    DailyReportAction,
    DailyReportFacts,
    DailyReportView,
)
from app.core.database_core import get_session_factory
from app.crud.daily_reporting_projection import (
    read_prior_verified_sources,
)
from app.crud.notification_crud import locked_preference, locked_report
from app.identity.notification_channel import (
    NotificationChannelError,
    resolve_telegram_notification_channel,
)
from app.schemas.notification_preferences_schemas import (
    NotificationPreferenceUpdate,
)
from app.services.bot_account_service import (
    get_user_by_telegram_subject,
)
from app.services.daily_report_delivery import report_facts
from app.services.notification_preferences_service import (
    update_notification_preferences,
)


@dataclass(frozen=True)
class DailyInteraction:
    language: str
    enabled: bool
    revision: int
    view: DailyReportView
    facts: DailyReportFacts | None = None
    invite: bool = False


async def resolve_daily_interaction(
    *,
    telegram_id: int,
    chat_id: int,
    message_id: int,
    ref: DailyCallbackRef,
) -> DailyInteraction | None:
    (
        'Own the protected transaction; return only an authorized '
        'presentation DTO.'
    )
    if (
        telegram_id != chat_id
        or message_id <= 0
        or (ref.message_id is not None and ref.message_id != message_id)
    ):
        return None
    async with get_session_factory().begin() as db:
        owner = await get_user_by_telegram_subject(
            db, tg_id=telegram_id
        )
        if owner is None or not owner.is_active:
            return None
        gid = int(owner.global_id)
        preference = await locked_preference(db, gid)
        state = await locked_report(db, gid)
        try:
            channel = await resolve_telegram_notification_channel(
                db, global_id=gid
            )
        except NotificationChannelError:
            return None
        if not (
            preference is not None
            and preference.language is not None
            and state is not None
            and state.delivery_status == "sent"
            and channel is not None
            and channel.tg_id == chat_id
            and state.telegram_chat_id == chat_id
            and state.telegram_message_id == message_id
            and state.period_end == ref.period_end
            and state.period_start is not None
        ):
            return None
        if ref.action == DailyReportAction.INVITE:
            return DailyInteraction(
                preference.language,
                preference.enabled,
                preference.revision,
                DailyReportView.SUMMARY,
                invite=True,
            )
        view = DailyReportView.SUMMARY
        if ref.action == DailyReportAction.ENERGY:
            view = DailyReportView.ENERGY
        elif ref.action == DailyReportAction.REFERRALS:
            view = DailyReportView.REFERRALS
        enabled, revision = preference.enabled, preference.revision
        if ref.revision == revision and ref.action in {
            DailyReportAction.NOTIFICATIONS_OFF,
            DailyReportAction.NOTIFICATIONS_ON,
        }:
            updated = await update_notification_preferences(
                db,
                global_id=gid,
                update=NotificationPreferenceUpdate(
                    expected_revision=ref.revision,
                    enabled=ref.action
                    == DailyReportAction.NOTIFICATIONS_ON,
                ),
            )
            enabled, revision = updated.enabled, updated.revision
        facts = report_facts(
            period_start=state.period_start,
            period_end=ref.period_end,
            sources=read_prior_verified_sources(state),
        )
        return DailyInteraction(
            preference.language, enabled, revision, view, facts
        )
