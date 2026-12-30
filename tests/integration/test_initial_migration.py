import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlmodel import SQLModel

import contracting_hub.models  # noqa: F401
from contracting_hub.config import get_settings
from contracting_hub.repositories import CONTRACT_SEARCH_INDEX_TABLE_NAME
from contracting_hub.services import SEARCH_INDEX_SHADOW_TABLE_NAMES


def _database_url(database_path: Path) -> str:
    return f"sqlite:///{database_path}"


def _load_alembic_config() -> Config:
    settings = get_settings()
    return Config(str(settings.alembic_config_path))


def _schema_snapshot(database_url: str) -> dict[str, dict[str, object]]:
    engine = sa.create_engine(database_url)
    inspector = inspect(engine)
    tables = sorted(
        table
        for table in inspector.get_table_names()
        if table != "alembic_version" and table not in SEARCH_INDEX_SHADOW_TABLE_NAMES
    )

    return {
        table: {
            "columns": [
                (column["name"], str(column["type"]), column["nullable"])
                for column in inspector.get_columns(table)
            ],
            "indexes": sorted(
                (
                    index["name"],
                    tuple(index["column_names"]),
                    bool(index.get("unique")),
                )
                for index in inspector.get_indexes(table)
            ),
            "unique_constraints": sorted(
                (constraint["name"], tuple(constraint["column_names"]))
                for constraint in inspector.get_unique_constraints(table)
            ),
            "check_constraints": sorted(
                (constraint["name"], constraint["sqltext"])
                for constraint in inspector.get_check_constraints(table)
            ),
            "foreign_keys": sorted(
                (
                    tuple(foreign_key["constrained_columns"]),
                    foreign_key["referred_table"],
                    tuple(foreign_key["referred_columns"]),
                )
                for foreign_key in inspector.get_foreign_keys(table)
            ),
        }
        for table in tables
    }


def test_initial_migration_matches_model_registry_schema(
    tmp_path: Path,
    monkeypatch,
) -> None:
    migrated_database_path = tmp_path / "migrated.db"
    direct_database_path = tmp_path / "direct.db"

    monkeypatch.setenv("CONTRACTING_HUB_DB_URL", _database_url(migrated_database_path))
    get_settings.cache_clear()
    command.upgrade(_load_alembic_config(), "head")

    direct_engine = sa.create_engine(_database_url(direct_database_path))
    SQLModel.metadata.create_all(direct_engine)

    assert _schema_snapshot(_database_url(migrated_database_path)) == _schema_snapshot(
        _database_url(direct_database_path)
    )


def test_initial_migration_downgrades_to_base(tmp_path: Path, monkeypatch) -> None:
    database_path = tmp_path / "downgrade.db"

    monkeypatch.setenv("CONTRACTING_HUB_DB_URL", _database_url(database_path))
    get_settings.cache_clear()
    alembic_config = _load_alembic_config()

    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")

    inspector = inspect(sa.create_engine(_database_url(database_path)))

    assert inspector.get_table_names() == ["alembic_version"]


def test_head_migration_creates_contract_search_index(tmp_path: Path, monkeypatch) -> None:
    database_path = tmp_path / "search.db"

    monkeypatch.setenv("CONTRACTING_HUB_DB_URL", _database_url(database_path))
    get_settings.cache_clear()
    command.upgrade(_load_alembic_config(), "head")

    engine = sa.create_engine(_database_url(database_path))
    with engine.connect() as connection:
        search_schema_sql = connection.execute(
            sa.text(
                """
                SELECT sql
                FROM sqlite_master
                WHERE name = :table_name
                """
            ),
            {"table_name": CONTRACT_SEARCH_INDEX_TABLE_NAME},
        ).scalar_one()

    assert "CREATE VIRTUAL TABLE contract_search_index USING fts5" in search_schema_sql


def test_dropping_the_picture_path_keeps_every_profile(tmp_path: Path, monkeypatch) -> None:
    database_url = _database_url(tmp_path / "pictures.db")
    monkeypatch.setenv("CONTRACTING_HUB_DB_URL", database_url)
    get_settings.cache_clear()
    alembic_config = _load_alembic_config()
    command.upgrade(alembic_config, "72fc0afee321")
    engine = sa.create_engine(database_url)
    now = "2026-12-24 00:00:00"
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO users (id, email, password_hash, role, status, created_at, updated_at)"
            " VALUES (1, 'alice@example.com', 'hash', 'USER', 'ACTIVE', ?, ?)",
            (now, now),
        )
        connection.exec_driver_sql(
            "INSERT INTO profiles (user_id, username, bio, avatar_path, created_at, updated_at)"
            " VALUES (1, 'alice', 'Builds', 'avatars/alice.png', ?, ?)",
            (now, now),
        )

    command.upgrade(alembic_config, "head")

    with engine.connect() as connection:
        [profile] = connection.exec_driver_sql("SELECT * FROM profiles").mappings()
    assert "avatar_path" not in profile
    assert (profile["user_id"], profile["username"], profile["bio"]) == (1, "alice", "Builds")


def _fill_database_before_email_tokens(tmp_path: Path, monkeypatch) -> str:
    """One account with a session, a star and a rating, as the previous release left them."""
    database_url = _database_url(tmp_path / "filled.db")
    monkeypatch.setenv("CONTRACTING_HUB_DB_URL", database_url)
    get_settings.cache_clear()
    command.upgrade(_load_alembic_config(), "a3c1e07b52d9")
    now = "2026-12-24 00:00:00"
    rows = {
        "users": {
            "email": "alice@example.com",
            "password_hash": "hash",
            "role": "USER",
            "status": "ACTIVE",
        },
        "auth_sessions": {"user_id": 1, "session_token_hash": "abc", "expires_at": now},
        "contracts": {
            "slug": "escrow",
            "contract_name": "con_escrow",
            "display_name": "Escrow",
            "short_summary": "Escrow",
            "long_description": "Escrow",
            "status": "PUBLISHED",
            "featured": False,
            "tags": "[]",
        },
        "stars": {"user_id": 1, "contract_id": 1},
        "ratings": {"user_id": 1, "contract_id": 1, "score": 5},
    }
    with sa.create_engine(database_url).begin() as connection:
        for table, row in rows.items():
            values = {"id": 1, "created_at": now, "updated_at": now, **row}
            names = ", ".join(values)
            marks = ", ".join(f":{name}" for name in values)
            connection.execute(sa.text(f"INSERT INTO {table} ({names}) VALUES ({marks})"), values)
    return database_url


def _rows(database_url: str, table: str) -> list[dict[str, object]]:
    with sa.create_engine(database_url).connect() as connection:
        return [
            dict(row) for row in connection.exec_driver_sql(f"SELECT * FROM {table}").mappings()
        ]


def test_existing_accounts_keep_everything_and_start_unconfirmed(
    tmp_path: Path, monkeypatch
) -> None:
    database_url = _fill_database_before_email_tokens(tmp_path, monkeypatch)
    tables = ("users", "auth_sessions", "contracts", "stars", "ratings")
    before = {table: _rows(database_url, table) for table in tables}

    command.upgrade(_load_alembic_config(), "head")

    after = {table: _rows(database_url, table) for table in tables}
    assert after["users"][0].pop("email_confirmed_at") is None
    assert after == before


def test_an_upgrade_waits_for_another_one(project_root: Path, tmp_path: Path, monkeypatch) -> None:
    database_url = _fill_database_before_email_tokens(tmp_path, monkeypatch)

    # The first upgrade is about to finish when the second one starts.
    first = sqlite3.connect(tmp_path / "filled.db", isolation_level=None)
    first.execute("BEGIN IMMEDIATE")
    first.execute("UPDATE alembic_version SET version_num = 'c5d2f0a94e17'")
    second = subprocess.Popen(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project_root,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(3)
    first.execute("COMMIT")
    first.close()

    errors = second.communicate()[1]
    assert second.returncode == 0, errors
    head = ScriptDirectory.from_config(_load_alembic_config()).get_current_head()
    assert _rows(database_url, "alembic_version") == [{"version_num": head}]
