"""Database engine and session helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlmodel import Session

from contracting_hub.config import get_settings


def _enforce_foreign_keys(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@lru_cache
def engine_for(database_url: str) -> Engine:
    """Return the one engine of a database. SQLite checks foreign keys only when it is told to."""
    engine = create_engine(database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enforce_foreign_keys)
    return engine


def get_engine() -> Engine:
    """Return the configured SQLAlchemy engine."""
    settings = get_settings()
    settings.ensure_local_paths()
    return engine_for(settings.database_url)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Yield a SQLModel session bound to the configured engine."""
    with Session(get_engine()) as session:
        yield session


__all__ = ["engine_for", "get_engine", "session_scope"]
