(
    'Cycle 0070: collection evidence and verified owner interval '
    'storage.'
)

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
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

CORE = "efhc_core"


class VipNftOwner(Base):
    (
        'Raw provider evidence, not by itself a verified financial '
        'interval.\n\n    Snapshot rows expose the current observed '
        'state; transfer rows preserve\n    event evidence even if '
        'older than the first complete snapshot.\n    '
    )

    __tablename__ = "vip_nft_owners"
    __table_args__ = (
        UniqueConstraint(
            "nft_address", "source", "tx_lt", name="uq_vip_nft_evidence"
        ),
        CheckConstraint(
            "nft_index >= 0 AND tx_lt >= 0",
            name="ck_vip_nft_nonnegative",
        ),
        CheckConstraint(
            (
                "(source = 'snapshot' AND tx_hash IS NULL AND "
                'effective_at IS NULL AND old_wallet_address IS NULL '
                "AND on_sale IS NOT NULL) OR (source = 'transfer' AND "
                'tx_hash IS NOT NULL AND effective_at IS NOT NULL AND '
                'old_wallet_address IS NOT NULL AND on_sale IS NULL '
                'AND reported_real_owner IS NULL AND superseded_at IS '
                'NULL)'
            ),
            name="ck_vip_nft_source_shape",
        ),
        CheckConstraint(
            "superseded_at IS NULL OR superseded_at >= observed_at",
            name="ck_vip_nft_observation_order",
        ),
        Index(
            "uq_vip_nft_current_item",
            "nft_address",
            unique=True,
            postgresql_where=text(
                "source = 'snapshot' AND superseded_at IS NULL"
            ),
        ),
        Index(
            "ix_vip_nft_current_wallet",
            "wallet_address",
            postgresql_where=text(
                "source = 'snapshot' AND superseded_at IS NULL"
            ),
        ),
        Index(
            "ix_vip_nft_transfer_time",
            "effective_at",
            postgresql_where=text("source = 'transfer'"),
        ),
        {"schema": CORE},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nft_address: Mapped[str] = mapped_column(Text, nullable=False)
    nft_index: Mapped[Decimal] = mapped_column(
        Numeric(78, 0), nullable=False
    )
    wallet_address: Mapped[str] = mapped_column(Text, nullable=False)
    reported_real_owner: Mapped[str | None] = mapped_column(Text)
    on_sale: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    tx_lt: Mapped[Decimal] = mapped_column(
        Numeric(20, 0), nullable=False
    )
    tx_hash: Mapped[str | None] = mapped_column(Text)
    old_wallet_address: Mapped[str | None] = mapped_column(Text)
    effective_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    superseded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class VipWalletBindingHistory(Base):
    (
        'Prospective eligibility; independent of physical binding '
        'deletion.'
    )

    __tablename__ = "vip_wallet_binding_history"
    __table_args__ = (
        UniqueConstraint(
            "wallet_address",
            "eligible_from",
            name="uq_vip_binding_start",
        ),
        CheckConstraint(
            "eligible_until IS NULL OR eligible_until > eligible_from",
            name="ck_vip_binding_interval",
        ),
        Index(
            "uq_vip_binding_open_wallet",
            "wallet_address",
            unique=True,
            postgresql_where=text("eligible_until IS NULL"),
        ),
        Index(
            "ix_vip_binding_owner_start", "global_id", "eligible_from"
        ),
        {"schema": CORE},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    global_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "efhc_core.users.global_id",
            name="fk_vip_binding_global_id",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
    )
    wallet_address: Mapped[str] = mapped_column(Text, nullable=False)
    eligible_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    eligible_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class VipPeriod(Base):
    """Global ID VIP-status intervals confirmed through vip_until.

    Adjacent confirmed coverage extends an ongoing interval in place.
    vip_until is not necessarily a proven final deactivation timestamp.
    Unknown tails are excluded from finance; never use observation time
    as a substitute for the event that changed eligibility.
    """

    __tablename__ = "vip_periods"
    __table_args__ = (
        CheckConstraint(
            "vip_until > vip_from AND prefix_us >= 0",
            name="ck_vip_period_interval",
        ),
        CheckConstraint(
            "nft_count IS NULL OR nft_count > 0",
            name="ck_vip_period_nft_count",
        ),
        {"schema": CORE},
    )

    global_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "efhc_core.users.global_id",
            name="fk_vip_period_global_id",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        primary_key=True,
    )
    vip_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )
    vip_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    prefix_us: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # NULL denotes historical OR-only evidence, never fabricated
    # multiplicity.
    nft_count: Mapped[int | None] = mapped_column(Integer)
