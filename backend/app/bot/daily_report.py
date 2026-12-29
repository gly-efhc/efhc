(
    'Pure daily report presentation; no account lookup, I/O action, '
    'send or handler.\n\nThe caller must supply confirmed per-field '
    'facts, including the source\nboundary of retained values. All '
    'callback data are untrusted references:\nthe future handler must '
    'bind the private Telegram subject and actual\nmessage ID to the '
    'current stored report, period and preference revision.\n'
)

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    WebAppInfo,
)

# OWNER-approved daily artwork; invitations remain a separate static
# image.
DAILY_REPORT_ANIMATION = (
    Path(__file__).resolve().parent / "assets" / "efhc-daily-earth.mp4"
)
_COPY = json.loads(
    Path(__file__)
    .with_name("daily_report_labels.json")
    .read_text(encoding="utf-8")
)
_INVITE_LABELS = json.loads(
    Path(__file__)
    .with_name("referral_invite_labels.json")
    .read_text(encoding="utf-8")
)
if set(_COPY) != set(_INVITE_LABELS) or len(_COPY) != 22:
    raise RuntimeError("Daily report locale registry mismatch")

_MAX_CAPTION_UNITS = 1024
_MAX_CALLBACK_BYTES = 64
_MAX_REVISION = 9_007_199_254_740_991
_MAX_BIGINT = 9_223_372_036_854_775_807
_D8 = 100_000_000
_MAX_D8 = 10**30 - 1

_CALLBACK = re.compile(
    r"efhc:daily:1:(s|e|r|i|n0|n1):([0-9]{8}):"
    r"(0|[1-9][0-9]{0,15}):(0|[1-9][0-9]{0,18})"
)


class DailyReportView(StrEnum):
    SUMMARY = "s"
    ENERGY = "e"
    REFERRALS = "r"


class DailyReportAction(StrEnum):
    SUMMARY = "s"
    ENERGY = "e"
    REFERRALS = "r"
    INVITE = "i"
    NOTIFICATIONS_OFF = "n0"
    NOTIFICATIONS_ON = "n1"


@dataclass(frozen=True)
class QualifiedMetric:
    (
        'One exact metric and the boundary of its confirmed source.\n\n'
        '    A missing value is represented only by None with no '
        'provenance.\n    A period metric carries both source '
        'boundaries; a cumulative/count\n    snapshot carries '
        'source_end only. A retained value keeps its old dates.\n    '
    )

    value: Decimal | int | None
    source_end: datetime | None = None
    source_start: datetime | None = None


@dataclass(frozen=True)
class DailyReportFacts:
    period_start: datetime
    period_end: datetime
    generated_period_kwh: QualifiedMetric
    generated_total_kwh: QualifiedMetric
    referrals_active: QualifiedMetric
    referrals_inactive: QualifiedMetric
    referrals_total: QualifiedMetric
    referrals_new_active_period: QualifiedMetric


@dataclass(frozen=True)
class DailyCallbackRef:
    action: DailyReportAction
    period_end: datetime
    revision: int
    # Initial send has no message ID yet; the eventual handler must
    # compare
    # the callback's ACTUAL Telegram message.id to the persisted
    # delivery.
    # Edited keyboards include the exact known ID in this reference as
    # well.
    message_id: int | None = None


@dataclass(frozen=True)
class DailyReportCard:
    animation: str | InputFile
    caption: str
    reply_markup: InlineKeyboardMarkup
    parse_mode: None = None


def _boundary(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Aware daily report boundary required")
    utc = value.astimezone(UTC)
    if utc.time() != time(13):
        raise ValueError("Daily report boundary must be 13:00 UTC")
    return utc


def _period(
    start: datetime, end: datetime
) -> tuple[datetime, datetime]:
    first, last = _boundary(start), _boundary(end)
    if last - first != timedelta(days=1):
        raise ValueError(
            "Daily report period must span exactly 24 hours"
        )
    return first, last


def daily_report_locale(language: str | None) -> str:
    (
        'Use the authoritative stored app locale; no fallback before '
        'sync.'
    )
    if language == "pt":
        return "pt-PT"
    if language is None or language not in _COPY:
        raise ValueError(
            "Daily report requires a synchronized app locale"
        )
    return language


def encode_daily_callback(reference: DailyCallbackRef) -> str:
    end = _boundary(reference.period_end)
    if not isinstance(reference.action, DailyReportAction):
        raise ValueError("Invalid daily report callback action")
    if (
        type(reference.revision) is not int
        or not 0 <= reference.revision <= _MAX_REVISION
    ):
        raise ValueError("Invalid daily report preference revision")
    mid = 0 if reference.message_id is None else reference.message_id
    if type(mid) is not int or not 0 <= mid <= _MAX_BIGINT:
        raise ValueError("Invalid daily report message reference")
    if reference.message_id is not None and mid == 0:
        raise ValueError(
            "Actual daily report message ID must be positive"
        )
    stamp = f"{end.year:04d}{end.month:02d}{end.day:02d}"
    payload = (
        'efhc:daily:1:'
        f"""{reference.action.value}"""
        ':'
        f"""{stamp}"""
        ':'
        f"""{reference.revision}"""
        ':'
        f"""{mid}"""
    )
    if len(payload.encode("utf-8")) > _MAX_CALLBACK_BYTES:
        raise ValueError("Daily report callback exceeds Telegram limit")
    return payload


def decode_daily_callback(
    payload: str | None,
) -> DailyCallbackRef | None:
    """Parse a bounded reference only; parsing is not authorization."""
    if (
        not isinstance(payload, str)
        or len(payload) > _MAX_CALLBACK_BYTES
    ):
        return None
    matched = _CALLBACK.fullmatch(payload)
    if matched is None:
        return None
    action, stamp, revision, mid = matched.groups()
    try:
        date_value = date(
            int(stamp[:4]), int(stamp[4:6]), int(stamp[6:])
        )
        ref = DailyCallbackRef(
            DailyReportAction(action),
            datetime.combine(date_value, time(13), UTC),
            int(revision),
            int(mid) or None,
        )
        return ref if encode_daily_callback(ref) == payload else None
    except ValueError:
        return None


def _energy(value: Decimal | int) -> str:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
    ):
        raise ValueError("Exact nonnegative Decimal energy required")
    # No Decimal context rounding, float conversion or formatting
    # truncation.
    if value.is_zero():
        return "0.00000000 kWh"
    decimal_tuple = value.as_tuple()
    if (
        len(decimal_tuple.digits) > 30
        or abs(int(decimal_tuple.exponent)) > 30
    ):
        raise ValueError(
            "Energy representation exceeds bounded D8 storage"
        )
    numerator, denominator = value.as_integer_ratio()
    if _D8 % denominator:
        raise ValueError("Energy does not have exact D8 precision")
    d8 = numerator * (_D8 // denominator)
    if d8 > _MAX_D8:
        raise ValueError(
            "Energy exceeds the canonical D8 storage range"
        )
    whole, fraction = divmod(d8, _D8)
    return f"{whole}.{fraction:08d} kWh"


def _count(value: Decimal | int) -> str:
    if type(value) is not int or not 0 <= value <= _MAX_BIGINT:
        raise ValueError("Exact nonnegative referral count required")
    return str(value)


def _metric_line(
    label: str,
    fact: QualifiedMetric,
    *,
    report_end: datetime,
    interval: bool,
    energy: bool,
    stale_label: str,
    actual_observation: bool = False,
) -> str:
    if fact.value is None:
        if fact.source_end is not None or fact.source_start is not None:
            raise ValueError(
                "Missing daily report value cannot have provenance"
            )
        return f"{label}: —"
    if fact.source_end is None:
        raise ValueError(
            "Confirmed daily report value requires source boundary"
        )
    if actual_observation:
        if fact.source_end.utcoffset() is None:
            raise ValueError("Aware observation timestamp required")
        end = fact.source_end.astimezone(UTC)
    else:
        end = _boundary(fact.source_end)
        if end > report_end:
            raise ValueError(
                "A report may not include future interval data"
            )
    if interval:
        if fact.source_start is None:
            raise ValueError(
                "Confirmed daily period value requires both boundaries"
            )
        _, end = _period(fact.source_start, end)
    elif fact.source_start is not None:
        raise ValueError(
            "Point-in-time report value cannot claim a period"
        )
    value = _energy(fact.value) if energy else _count(fact.value)
    # Telegram controls text wrapping: separate labels and long exact
    # numbers,
    # preserving every digit (including trailing D8 zeroes).
    line = f"{label}: " + ("\n" if len(value) > 20 else "") + value
    if end < report_end:
        line += f" · {stale_label}"
    return line


def _coherent_referrals(facts: DailyReportFacts) -> None:
    active, inactive, total = (
        facts.referrals_active,
        facts.referrals_inactive,
        facts.referrals_total,
    )
    if (
        active.value is not None
        and inactive.value is not None
        and total.value is not None
        and active.source_end == inactive.source_end == total.source_end
        and active.value + inactive.value != total.value
    ):
        raise ValueError(
            "Confirmed referral counts contradict their total"
        )
    new = facts.referrals_new_active_period
    if (
        new.value is not None
        and active.value is not None
        and new.source_end == active.source_end
    ) and new.value > active.value:
        raise ValueError("Newly active referrals exceed total active")


def render_daily_caption(
    facts: DailyReportFacts,
    *,
    language: str,
    view: DailyReportView = DailyReportView.SUMMARY,
) -> str:
    (
        'One concise caption; historical callbacks resolve to the same '
        'summary.'
    )
    if not isinstance(view, DailyReportView):
        raise ValueError("Invalid daily report presentation view")
    _, end = _period(facts.period_start, facts.period_end)
    locale = daily_report_locale(language)
    copy = _COPY[locale]

    def row(
        label: str,
        fact: QualifiedMetric,
        *,
        interval: bool = False,
        energy: bool = False,
        actual_observation: bool = False,
    ) -> str:
        return _metric_line(
            copy[label],
            fact,
            report_end=end,
            interval=interval,
            energy=energy,
            stale_label=copy["stale"],
            actual_observation=actual_observation,
        )

    _coherent_referrals(facts)
    total = facts.referrals_total
    active = facts.referrals_active
    # Preserve exact per-field validation, even for the condensed group.
    total_line = row("referrals", total)
    active_line = row("active", active)
    row("inactive", facts.referrals_inactive)
    if (
        total.value is not None
        and active.value is not None
        and total.source_end == active.source_end
    ):
        count = int(active.value)
        active_count = copy["active_count"].format(count=count)
        if locale == "ru":
            suffix = (
                "активный"
                if count % 10 == 1 and count % 100 != 11
                else ("активных")
            )
            active_count = f"{count} {suffix}"
        elif locale == "uk":
            suffix = (
                "активний"
                if count % 10 == 1 and count % 100 != 11
                else "активних"
            )
            active_count = f"{count} {suffix}"
        referral_line = (
            f"""{copy['referrals']}"""
            ': '
            f"""{_count(total.value)}"""
            ' ('
            f"""{active_count}"""
            ')'
        )
        if total.source_end is not None and total.source_end < end:
            referral_line += f" · {copy['stale']}"
    else:
        referral_line = f"{total_line}\n{active_line}"

    caption = "\n".join(
        (
            f"⚡ {copy['title']}",
            "",
            row(
                "energy_period",
                facts.generated_period_kwh,
                interval=True,
                energy=True,
            ),
            row(
                "energy_total",
                facts.generated_total_kwh,
                energy=True,
                actual_observation=True,
            ),
            "",
            referral_line,
            row(
                "ref_new",
                facts.referrals_new_active_period,
                interval=True,
            ),
        )
    )
    # Plain text / parse_mode=None; checking UTF-16 code units is
    # conservative
    # relative to Unicode code points. Never cut a canonical value.
    if len(caption.encode("utf-16-le")) // 2 > _MAX_CAPTION_UNITS:
        raise ValueError("Daily report caption exceeds Telegram limit")
    return caption


def daily_report_keyboard(
    *,
    language: str,
    period_end: datetime,
    enabled: bool,
    revision: int,
    app_url: str,
    view: DailyReportView = DailyReportView.SUMMARY,
    message_id: int | None = None,
) -> InlineKeyboardMarkup:
    if (
        not isinstance(view, DailyReportView)
        or type(enabled) is not bool
    ):
        raise ValueError("Invalid daily report keyboard state")
    locale = daily_report_locale(language)
    copy = _COPY[locale]
    url = urlsplit(app_url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
    ):
        raise ValueError(
            "Daily report requires the configured HTTPS Mini App URL"
        )

    def button(
        label: str, action: DailyReportAction
    ) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            text=label,
            callback_data=encode_daily_callback(
                DailyCallbackRef(
                    action, period_end, revision, message_id
                ),
            ),
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=copy["open_app"],
                    web_app=WebAppInfo(url=app_url),
                )
            ],
            [
                button(
                    str(_INVITE_LABELS[locale][0]),
                    DailyReportAction.INVITE,
                )
            ],
            [
                button(
                    (
                        f"""{copy['notifications']}"""
                        ': '
                        f"""{copy['on'] if enabled else copy['off']}"""
                    ),
                    DailyReportAction.NOTIFICATIONS_OFF
                    if enabled
                    else DailyReportAction.NOTIFICATIONS_ON,
                )
            ],
        ]
    )


def render_daily_report(
    facts: DailyReportFacts,
    *,
    language: str,
    enabled: bool,
    revision: int,
    animation: str | InputFile,
    app_url: str,
    view: DailyReportView = DailyReportView.SUMMARY,
    message_id: int | None = None,
) -> DailyReportCard:
    (
        'Build a single animation+caption+keyboard DTO. No Telegram '
        'action occurs.'
    )
    if not isinstance(animation, (str, InputFile)) or (
        isinstance(animation, str) and not animation.strip()
    ):
        raise ValueError(
            "Daily report requires the shared branded animation"
        )
    return DailyReportCard(
        animation=animation,
        caption=render_daily_caption(
            facts, language=language, view=view
        ),
        reply_markup=daily_report_keyboard(
            language=language,
            period_end=facts.period_end,
            enabled=enabled,
            revision=revision,
            app_url=app_url,
            view=view,
            message_id=message_id,
        ),
    )
