"""Encrypted TON credentials, separate from business settings."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, SCHEMA


class TonProviderCredential(Base):
    __tablename__ = "ton_provider_credentials"
    __table_args__ = (
        CheckConstraint(
            "provider IN ('tonapi','toncenter')",
            name="ck_ton_provider_credentials_provider",
        ),
        {"schema": SCHEMA},
    )

    provider: Mapped[str] = mapped_column(
        String(16), primary_key=True
    )
    encrypted_api_key: Mapped[str] = mapped_column(
        Text, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(),
    )
