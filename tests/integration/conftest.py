"""The website on a copy of the seeded catalog, without a browser."""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from html import unescape
from pathlib import Path

import pytest
from httpx2 import Response
from sqlmodel import Session
from starlette.testclient import TestClient

from contracting_hub import database
from contracting_hub.app import app
from contracting_hub.config import get_settings, sqlite_url_for_path
from tests.accounts import register_confirmed_user
from tests.catalog_seed import write_seeded_database
from tests.smtp_server import MailServer, running_mail_server

PASSWORD = "correct horse battery staple"


def words(response: Response, test_id: str = "") -> str:
    """Return what a page says, from the element with a test id to the end of the page."""
    start = response.text.index(f'data-testid="{test_id}"') if test_id else 0
    body = re.sub(r"<(script|style|svg|title)\b.*?</\1>", " ", response.text[start:], flags=re.S)
    return " ".join(unescape(re.sub(r"<[^>]+>|^[^>]*>", " ", body)).split())


@pytest.fixture(scope="session")
def seeded_database(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("catalog") / "hub.db"
    write_seeded_database(path)
    return path


@pytest.fixture
def catalog_db(seeded_database: Path, tmp_path: Path, monkeypatch) -> Iterator[Session]:
    """Open a session on the database that the website of this test uses."""
    path = shutil.copy(seeded_database, tmp_path / "hub.db")
    engine = database.engine_for(sqlite_url_for_path(path))
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def client(catalog_db: Session) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://hub.test") as client:
        yield client


@pytest.fixture
def mail_server(monkeypatch) -> Iterator[MailServer]:
    with running_mail_server() as server:
        for name, value in {
            "CONTRACTING_HUB_PUBLIC_URL": "https://hub.example.test",
            "SMTP_HOST": "127.0.0.1",
            "SMTP_PORT": str(server.port),
            "SMTP_USE_TLS": "false",
            "CONTACT_EMAIL_FROM": "hub@example.test",
        }.items():
            monkeypatch.setenv(name, value)
        get_settings.cache_clear()
        yield server


@pytest.fixture
def erin(client: TestClient, catalog_db: Session) -> TestClient:
    """A signed-in visitor with a confirmed address."""
    register_confirmed_user(
        session=catalog_db, email="erin@example.test", username="erin", password=PASSWORD
    )
    client.post("/login", data={"email": "erin@example.test", "password": PASSWORD})
    return client


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    client.post("/login", data={"email": "admin@example.com", "password": "secret-password"})
    return client
