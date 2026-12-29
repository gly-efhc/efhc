"""Single renewable USER journal-export checkpoint per Global ID."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import SCHEMA, Base


class UserJournalExportCheckpoint(Base):
    __tablename__ = "user_journal_export_checkpoint"
    __table_args__ = (
        CheckConstraint(
            (
                "state IN ('pending', 'sending', 'sent', 'uncertain', "
                "'rejected')"
            ),
            name="ck_user_journal_export_state",
        ),
        CheckConstraint(
            (
                'reserved_bonus >= 0 AND reserved_main >= 0 AND '
                'reserved_bonus + reserved_main = CASE WHEN paid THEN '
                '1 ELSE 0 END'
            ),
            name="ck_user_journal_export_reserve",
        ),
        Index(
            "ix_user_journal_export_active_lease",
            "lease_until",
            postgresql_where=text(
                "state IN ('pending', 'sending', 'uncertain')"
            ),
        ),
        {"schema": SCHEMA},
    )

    global_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(f"{SCHEMA}.users.global_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    last_free_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claim_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    lease_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    paid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reserved_bonus: Mapped[Decimal] = mapped_column(
        Numeric(30, 8), nullable=False
    )
    reserved_main: Mapped[Decimal] = mapped_column(
        Numeric(30, 8), nullable=False
    )
