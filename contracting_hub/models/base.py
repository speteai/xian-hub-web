"""Shared SQLModel base classes."""

from __future__ import annotations

from datetime import datetime, timezone

import sqlmodel


def utc_now() -> datetime:
    """Return an aware UTC timestamp for model defaults."""
    return datetime.now(timezone.utc)


class AppModel(sqlmodel.SQLModel):
    """Base model for all application tables."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)


class TimestampedModel(AppModel):
    """Mixin for tables that track creation and update times."""

    created_at: datetime = sqlmodel.Field(default_factory=utc_now, nullable=False, index=True)
    updated_at: datetime = sqlmodel.Field(
        default_factory=utc_now,
        nullable=False,
        index=True,
        sa_column_kwargs={"onupdate": utc_now},
    )


__all__ = ["AppModel", "TimestampedModel", "utc_now"]
