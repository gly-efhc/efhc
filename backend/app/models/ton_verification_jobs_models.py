"""Durable TON verification work references, never financial truth."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, Identity, Index,
    Integer, String, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, SCHEMA


class TonVerificationJobRow(Base):
    __tablename__ = "ton_verification_jobs"
    __table_args__ = (
        UniqueConstraint("kind", "reference", name="uq_ton_verify_kind_reference"),
        CheckConstraint(
            "kind IN ('shop_submission','deposit_submission',"
            "'payout_verification','provider_recent','provider_history',"
            "'provider_reconcile','inbox_retry','http_request')",
            name="ck_ton_verify_kind",
        ),
        CheckConstraint(
            "priority IN (0,10,20)", name="ck_ton_verify_priority",
        ),
        CheckConstraint(
            "state IN ('pending','leased','done')", name="ck_ton_verify_state",
        ),
        CheckConstraint(
            "required_provider IS NULL OR required_provider IN ('tonapi','toncenter')",
            name="ck_ton_verify_required_provider",
        ),
        CheckConstraint(
            "preferred_provider IS NULL OR (preferred_provider IN "
            "('tonapi','toncenter') AND required_provider IS NULL AND state='pending')",
            name="ck_ton_verify_preferred_provider",
        ),
        CheckConstraint(
            "leased_provider IS NULL OR leased_provider IN ('tonapi','toncenter')",
            name="ck_ton_verify_leased_provider",
        ),
        CheckConstraint(
            "required_provider IS NULL OR leased_provider IS NULL "
            "OR required_provider = leased_provider",
            name="ck_ton_verify_provider_match",
        ),
        CheckConstraint(
            "(kind = 'provider_history' AND required_provider IS NOT NULL "
            "AND reference ~ '^(tonapi|toncenter):[1-9][0-9]{0,18}$' "
            "AND split_part(reference, ':', 1) = required_provider) OR "
            "(kind = 'deposit_submission' AND reference ~ "
            "'^[1-9][0-9]{0,18}:([1-9][0-9]{0,18}|[0-9a-f]{32})$') OR "
            "(kind = 'http_request' AND required_provider IS NOT NULL "
            "AND reference ~ '^[0-9a-f]{32}$') OR "
            "(kind NOT IN ('provider_history','deposit_submission','http_request') "
            "AND reference ~ '^[1-9][0-9]{0,18}$' "
            "AND (kind NOT IN ('provider_recent','provider_reconcile','inbox_retry') "
            "OR required_provider IS NULL))",
            name="ck_ton_verify_reference",
        ),
        CheckConstraint(
            "attempt_count >= 0", name="ck_ton_verify_attempt_count",
        ),
        CheckConstraint(
            "(state = 'pending' AND leased_provider IS NULL AND "
            "lease_token IS NULL AND lease_until IS NULL AND finished_at IS NULL) OR "
            "(state = 'leased' AND leased_provider IS NOT NULL AND "
            "lease_token IS NOT NULL AND lease_until IS NOT NULL AND finished_at IS NULL) OR "
            "(state = 'done' AND leased_provider IS NULL AND "
            "lease_token IS NULL AND lease_until IS NULL AND finished_at IS NOT NULL)",
            name="ck_ton_verify_lease_shape",
        ),
        CheckConstraint(
            "(kind <> 'http_request' AND request_deadline IS NULL "
            "AND technical_outcome IS NULL AND http_status IS NULL "
            "AND http_interval_ms IS NULL) OR "
            "(kind = 'http_request' AND required_provider IS NOT NULL "
            "AND preferred_provider IS NULL AND priority = 0 "
            "AND request_deadline IS NOT NULL AND ("
            "(state = 'pending' AND technical_outcome IS NULL "
            "AND http_status IS NULL AND http_interval_ms IS NULL) OR "
            "(state = 'leased' AND technical_outcome IS NOT NULL "
            "AND technical_outcome = 'admitted' "
            "AND http_status IS NULL AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000) OR "
            "(state = 'done' AND technical_outcome IS NOT NULL "
            "AND ((technical_outcome IN ('cancelled','expired') "
            "AND http_status IS NULL AND http_interval_ms IS NULL) OR "
            "(technical_outcome IN ('failed','unknown_after_admission') "
            "AND http_status IS NULL AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000) OR "
            "(technical_outcome = 'completed' AND http_status IS NOT NULL "
            "AND http_status BETWEEN 100 AND 599 AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000)))))",
            name="ck_ton_verify_http_shape",
        ),
        Index(
            "uq_ton_verify_one_provider_lease", "leased_provider", unique=True,
            postgresql_where=text("state = 'leased' AND kind <> 'http_request'"),
        ),
        Index(
            "ix_ton_verify_due", "due_at", "priority", "created_at", "id",
            postgresql_where=text("state = 'pending' AND kind <> 'http_request'"),
        ),
        Index(
            "uq_ton_verify_http_active", "leased_provider", unique=True,
            postgresql_where=text("state = 'leased' AND kind = 'http_request'"),
        ),
        Index(
            "ix_ton_verify_http_fifo", "required_provider", "id",
            postgresql_where=text("state = 'pending' AND kind = 'http_request'"),
        ),
        Index(
            "ix_ton_verify_finished", "finished_at",
            postgresql_where=text("state = 'done'"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    reference: Mapped[str] = mapped_column(String(128), nullable=False)
    required_provider: Mapped[str | None] = mapped_column(String(16))
    preferred_provider: Mapped[str | None] = mapped_column(String(16))
    priority: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"),
    )
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'pending'"),
    )
    due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    attempt_count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0"),
    )
    leased_provider: Mapped[str | None] = mapped_column(String(16))
    lease_token: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    technical_outcome: Mapped[str | None] = mapped_column(String(32))
    http_status: Mapped[int | None] = mapped_column(Integer)
    http_interval_ms: Mapped[int | None] = mapped_column(Integer)
