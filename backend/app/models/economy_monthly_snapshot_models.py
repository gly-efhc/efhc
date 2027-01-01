"""Permanent aggregate history: one UTC calendar month, no individual data."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, Numeric, SmallInteger,
    String, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, SCHEMA


class EconomyMonthlySnapshot(Base):
    __tablename__ = "economy_monthly_snapshot"
    __table_args__ = (
        CheckConstraint(
            "EXTRACT(DAY FROM month_start) = 1 AND period_end = (month_start + INTERVAL '1 month')::date",
            name="ck_economy_monthly_period",
        ),
        CheckConstraint(
            "(state = 'open' AND computed_at IS NULL) OR (state = 'closed' AND computed_at IS NOT NULL)",
            name="ck_economy_monthly_state",
        ),
        CheckConstraint(
            "coverage_scope = 'retained_verified'",
            name="ck_economy_monthly_scope",
        ),
        CheckConstraint(
            "external_proof_coverage IN ('pending', 'retained_verified', 'expired_possible')",
            name="ck_economy_monthly_external_proof",
        ),
        CheckConstraint(
            "NOT stock_exact_at_boundary OR (stock_as_of IS NOT NULL AND stock_as_of = (period_end::timestamp AT TIME ZONE 'UTC'))",
            name="ck_economy_monthly_stock_exact",
        ),
        CheckConstraint(
            "(history_origin = 'retained_record' AND history_start_at IS NOT NULL) "
            "OR (history_origin = 'activation_only' AND history_start_at IS NULL)",
            name="ck_economy_monthly_history_origin",
        ),
        {"schema": SCHEMA},
    )

    month_start: Mapped[date] = mapped_column(Date, primary_key=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    tracking_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    history_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    history_origin: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="activation_only"
    )
    state: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default="open"
    )
    computed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    proof_version: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("1")
    )
    coverage_scope: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="retained_verified"
    )
    external_proof_coverage: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="pending"
    )
    missing_proof_count: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    unassigned_confirmation_count: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    stock_as_of: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stock_exact_at_boundary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    pending_held_as_of: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    gram_paid_d9: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    gram_legacy_paid_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    usdt_paid_d6: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    efhc_paid_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    gram_received_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    usdt_received_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    efhc_received_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    receipts_total_efhc_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    vip_gram_paid_d9: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    vip_gram_legacy_paid_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    vip_usdt_paid_d6: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    vip_efhc_paid_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    withdrawals_paid_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    generation_credited_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    bonus_awarded_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_reserve_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_users_main_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_users_bonus_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_circulation_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_generated_kwh_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    stock_pending_kwh_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )
    sample_pending_held_d8: Mapped[Decimal | None] = mapped_column(
        Numeric(48, 0), nullable=True
    )


class EconomyDailySnapshot(Base):
    """Compact financial aggregates, independent of immutable months."""

    __tablename__ = "economy_daily_snapshot"
    __table_args__ = (
        CheckConstraint(
            "(flows IS NULL AND computed_at IS NULL "
            "AND coverage IS NULL) "
            "OR (flows IS NOT NULL AND computed_at IS NOT NULL "
            "AND coverage IS NOT NULL AND jsonb_typeof(flows)='object' "
            "AND coverage IN ('retained_verified', "
            "'expired_possible'))",
            name="ck_economy_daily_flows",
        ),
        CheckConstraint(
            "(stocks IS NULL AND stock_as_of IS NULL) OR "
            "(stocks IS NOT NULL AND stock_as_of IS NOT NULL "
            "AND jsonb_typeof(stocks)='object' "
            "AND (stock_as_of AT TIME ZONE 'UTC')::date = day_start)",
            name="ck_economy_daily_stocks",
        ),
        {"schema": SCHEMA},
    )

    day_start: Mapped[date] = mapped_column(Date, primary_key=True)
    computed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    coverage: Mapped[str | None] = mapped_column(
        String(24), nullable=True
    )
    flows: Mapped[dict[str, str | None] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    stock_as_of: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pending_held_as_of: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stocks: Mapped[dict[str, str | None] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
