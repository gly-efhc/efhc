"""Bounded notification preferences and current daily summary state."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import SCHEMA, Base


class UserNotificationPreference(Base):
    """One bounded server-owned row per Global ID."""

    __tablename__ = "user_notification_preferences"
    __table_args__ = (
        CheckConstraint(
            "revision >= 1",
            name="ck_user_notification_revision_positive",
        ),
        CheckConstraint(
            "language IS NULL OR language IN ('ru', 'en', 'uk', 'de', "
            "'fr', 'es', 'it', 'tr', 'pl', 'da', 'hi', 'id', 'sw', "
            "'pt', 'ko', 'ja', 'fil', 'ms', 'th', 'vi', 'nl', 'pt-BR')",
            name="ck_user_notification_language",
        ),
        {"schema": SCHEMA},
    )

    global_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            f"{SCHEMA}.users.global_id",
            name="fk_user_notification_preferences_owner",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        primary_key=True,
        autoincrement=False,
        nullable=False,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    language: Mapped[str | None] = mapped_column(
        String(12),
        nullable=True,
    )
    revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        onupdate=func.now(),
    )


class UserDailyReportState(Base):
    """One bounded server-owned row per Global ID."""

    __tablename__ = "user_daily_report_state"
    __table_args__ = (
        CheckConstraint(
            (
                '(baseline_at IS NULL AND baseline_total_kwh_d8 IS '
                'NULL AND baseline_proof IS NULL) OR (baseline_at IS '
                'NOT NULL AND baseline_total_kwh_d8 IS NOT NULL AND '
                'baseline_proof IS NOT NULL AND baseline_total_kwh_d8 '
                '>= 0)'
            ),
            name="ck_daily_report_baseline_shape",
        ),
        CheckConstraint(
            "(period_start IS NULL AND period_end IS NULL) OR "
            "(period_start IS NOT NULL AND period_end IS NOT NULL "
            "AND period_end > period_start)",
            name="ck_daily_report_period_shape",
        ),
        CheckConstraint(
            "delivery_status IN ('idle', 'claimed', 'sent', 'unknown', "
            "'failed', 'skipped')",
            name="ck_daily_report_delivery_status",
        ),
        CheckConstraint(
            (
                "(delivery_status = 'idle' AND claim_period_end IS "
                'NULL AND claimed_at IS NULL) OR (delivery_status <> '
                "'idle' AND claim_period_end IS NOT NULL AND "
                'claimed_at IS NOT NULL AND period_end IS NOT NULL AND '
                'claim_period_end = period_end)'
            ),
            name="ck_daily_report_claim_shape",
        ),
        CheckConstraint(
            "(generated_period_kwh_d8 IS NULL OR "
            "generated_period_kwh_d8 >= 0) AND (generated_total_kwh_d8 "
            "IS NULL OR generated_total_kwh_d8 >= 0)",
            name="ck_daily_report_energy_nonnegative",
        ),
        CheckConstraint(
            "(referrals_active IS NULL AND referrals_inactive IS NULL "
            "AND referrals_total IS NULL AND referrals_new_active IS "
            "NULL) OR (referrals_active IS NOT NULL AND "
            "referrals_inactive IS NOT NULL AND referrals_total IS NOT "
            "NULL AND referrals_new_active IS NOT NULL AND "
            "referrals_active >= 0 AND referrals_inactive >= 0 AND "
            "referrals_total = referrals_active + referrals_inactive "
            "AND referrals_new_active BETWEEN 0 AND referrals_active)",
            name="ck_daily_report_referrals_shape",
        ),
        CheckConstraint(
            (
                '(generated_period_kwh_d8 IS NULL AND '
                'generated_period_source_start IS NULL AND '
                'generated_period_source_end IS NULL AND '
                'generated_period_proof IS NULL) OR '
                '(generated_period_kwh_d8 IS NOT NULL AND '
                'generated_period_source_start IS NOT NULL AND '
                'generated_period_source_end IS NOT NULL AND '
                'generated_period_proof IS NOT NULL AND '
                "generated_period_proof ~ '^[0-9a-f]{64}$' AND "
                'period_end IS NOT NULL AND '
                'generated_period_source_start < '
                'generated_period_source_end AND '
                'generated_period_source_end <= period_end)'
            ),
            name="ck_daily_report_period_source",
        ),
        CheckConstraint(
            (
                '(generated_total_kwh_d8 IS NULL AND '
                'generated_total_as_of IS NULL AND '
                'generated_total_proof IS NULL) OR '
                '(generated_total_kwh_d8 IS NOT NULL AND '
                'generated_total_as_of IS NOT NULL AND '
                'generated_total_proof IS NOT NULL AND '
                "generated_total_proof = 'owner_projection_statement_ti"
                "mestamp')"
            ),
            name="ck_daily_report_total_source",
        ),
        CheckConstraint(
            (
                '(referrals_active IS NULL AND referrals_source_start '
                'IS NULL AND referrals_source_end IS NULL) OR '
                '(referrals_active IS NOT NULL AND '
                'referrals_source_start IS NOT NULL AND '
                'referrals_source_end IS NOT NULL AND period_end IS '
                'NOT NULL AND referrals_source_start < '
                'referrals_source_end AND referrals_source_end <= '
                'period_end)'
            ),
            name="ck_daily_report_referrals_source",
        ),
        CheckConstraint(
            (
                "(delivery_status = 'idle' AND telegram_chat_id IS "
                "NULL) OR (delivery_status <> 'idle' AND "
                'telegram_chat_id > 0 AND telegram_chat_id IS NOT NULL)'
            ),
            name="ck_daily_report_chat_shape",
        ),
        CheckConstraint(
            (
                "(delivery_status = 'sent' AND telegram_message_id IS "
                'NOT NULL AND telegram_message_id > 0) OR '
                "(delivery_status <> 'sent' AND telegram_message_id IS "
                'NULL)'
            ),
            name="ck_daily_report_message_shape",
        ),
        {"schema": SCHEMA},
    )

    global_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            f"{SCHEMA}.users.global_id",
            name="fk_user_daily_report_state_owner",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        primary_key=True,
        autoincrement=False,
        nullable=False,
    )
    baseline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    baseline_total_kwh_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(30, 0),
        nullable=True,
    )
    baseline_proof: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    generated_period_kwh_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(30, 0),
        nullable=True,
    )
    generated_total_kwh_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(30, 0),
        nullable=True,
    )
    referrals_active: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    referrals_inactive: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    referrals_total: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    referrals_new_active: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    generated_period_source_start: Mapped[datetime | None] = (
        mapped_column(
            DateTime(timezone=True),
            nullable=True,
        )
    )
    generated_period_source_end: Mapped[datetime | None] = (
        mapped_column(
            DateTime(timezone=True),
            nullable=True,
        )
    )
    generated_period_proof: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    generated_total_as_of: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    generated_total_proof: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    referrals_source_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    referrals_source_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    claim_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    delivery_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'idle'"),
    )
    # The Telegram message id is scoped to its actual verified private
    # chat.
    telegram_chat_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    telegram_message_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        onupdate=func.now(),
    )
