"""What the pages about address and password show, with a database and a mail server."""

from __future__ import annotations

import asyncio

import pytest
import reflex as rx
import sqlalchemy as sa
from reflex import constants
from reflex.istate.data import RouterData
from reflex.model import ModelRegistry
from sqlmodel import Session

from contracting_hub.config import get_settings
from contracting_hub.models import UserRole
from contracting_hub.services import mail
from contracting_hub.services.auth import login_user, register_user
from contracting_hub.states import AccountEmailState, AuthState, account_email
from tests.accounts import register_confirmed_user
from tests.smtp_server import mailed_link, running_mail_server

PASSWORD = "correct horse battery staple"


@pytest.fixture
def server(monkeypatch):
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
def session(server, tmp_path, monkeypatch):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'hub.db'}")
    ModelRegistry.get_metadata().create_all(engine)
    for module in ("services.account_email", "states.account_email", "states.auth"):
        monkeypatch.setattr(f"contracting_hub.{module}.session_scope", lambda: Session(engine))
    with Session(engine) as session:
        yield session


@pytest.fixture
def state(session) -> AccountEmailState:
    root = rx.State(_reflex_internal_init=True)
    return root.get_substate(AccountEmailState.get_full_name().split("."))


def _visit(state: AccountEmailState, address: str) -> None:
    data = {
        constants.RouteVar.PATH: address,
        constants.RouteVar.ORIGIN: address,
        constants.RouteVar.HEADERS: {"origin": "https://evil.example.test"},
        constants.RouteVar.SESSION_ID: "socket-1",
    }
    state.router = RouterData.from_router_data(data)


def _sign_in(state, session, email="alice@example.test") -> None:
    state.auth_session_token = login_user(
        session=session, email=email, password=PASSWORD
    ).session_token
    _visit(state, "/contracts/escrow")
    state.load_status()


def _run(state: AccountEmailState, updates) -> list[bool]:
    """Run a handler as Reflex does and return whether each update showed that it was sending."""

    async def collect() -> list[bool]:
        return [state.mail_pending async for _ in updates]

    return asyncio.run(collect())


def test_registering_mails_a_link_and_says_so(session, server, state) -> None:
    _visit(state, "/register")
    form = {"email": "alice@example.test", "username": "alice", "password": PASSWORD}

    events = state.submit_registration(form)

    assert "Check your mail" in str(events)
    link = mailed_link(server.last_to("alice@example.test"))
    assert link.startswith("https://hub.example.test/confirm-email#")
    state.load_status()
    assert (state.email_confirmed, state.awaited_address, state.link_sent) == (
        False,
        "alice@example.test",
        True,
    )


def test_registering_works_without_mail_settings(session, state, monkeypatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("CONTRACTING_HUB_ENV", "production")
    get_settings.cache_clear()
    _visit(state, "/register")

    event = state.submit_registration(
        {"email": "alice@example.test", "username": "alice", "password": PASSWORD}
    )

    assert "Check your mail" not in str(event)
    assert state.is_authenticated
    state.load_status()
    assert (state.can_send_mail, state.link_sent, state.mail_problem) == (False, False, "")


def test_only_administrators_read_which_settings_are_missing(session, state, monkeypatch) -> None:
    user = register_user(
        session=session, email="alice@example.test", username="alice", password=PASSWORD
    )
    user.role = UserRole.ADMIN
    session.commit()
    monkeypatch.setenv("CONTACT_EMAIL_FROM", "")
    get_settings.cache_clear()

    _sign_in(state, session)
    assert state.mail_problem.startswith("CONTACT_EMAIL_FROM")

    state.logout_current_user()
    state.load_status()
    assert state.mail_problem == ""


def test_sending_again_reports_success_and_a_dead_server(
    session, server, state, monkeypatch
) -> None:
    register_user(session=session, email="alice@example.test", username="alice", password=PASSWORD)
    _sign_in(state, session)
    assert state.link_sent is False

    assert _run(state, state.send_confirmation()) == [True]
    assert state.mail_success == "Sent to alice@example.test. The link works for 24 hours."
    assert (state.link_sent, state.mail_pending) == (True, False)

    server.answers["RCPT"] = b"550 no"
    _run(state, state.send_confirmation())
    assert (state.mail_success, state.mail_pending) == ("", False)
    assert "could not be sent" in state.mail_error

    # A server that never answers ends the wait, not the page.
    monkeypatch.setattr(mail, "SMTP_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(account_email, "MAIL_WAIT_SECONDS", 0.1)
    server.hanging = True
    _run(state, state.send_confirmation())
    assert "could not be sent" in state.mail_error


def test_sending_again_after_confirming_elsewhere_opens_the_ratings(session, server, state) -> None:
    user = register_user(
        session=session, email="alice@example.test", username="alice", password=PASSWORD
    )
    _sign_in(state, session)
    user.email_confirmed_at = user.created_at
    session.commit()

    assert _run(state, state.send_confirmation()) == []

    assert state.email_confirmed is True
    assert state.mail_success == "Your address is confirmed."
    assert server.mails == []


def test_a_session_that_ended_sends_nothing(session, server, state) -> None:
    register_user(session=session, email="alice@example.test", username="alice", password=PASSWORD)
    _sign_in(state, session)
    state.auth_session_token = "ended"

    assert _run(state, state.send_confirmation()) == []

    assert "Authentication is required" in state.mail_error
    assert server.mails == []


def test_the_address_form_puts_each_error_at_its_field(session, server, state) -> None:
    register_confirmed_user(
        session=session, email="alice@example.test", username="alice", password=PASSWORD
    )
    _sign_in(state, session)

    def change(email, password):
        _run(state, state.change_email({"email": email, "password": password}))
        return (state.change_email_error, state.change_password_error, state.mail_success)

    assert change("nonsense", PASSWORD) == ("Enter a valid email address.", "", "")
    assert change("new@example.test", "wrong") == ("", "This is not your current password.", "")
    assert change("alice@example.test", PASSWORD)[2] == "Your address stays as it is."
    assert change("new@example.test", PASSWORD)[2].startswith("Sent to new@example.test.")
    assert state.email_confirmed is True


def test_the_forgot_page_answers_and_starts_clean(session, server, state) -> None:
    _visit(state, "/forgot-password")
    state.submit_forgot({"email": "nonsense"})
    assert (state.change_email_error, state.mail_success) == ("Enter a valid email address.", "")

    state.submit_forgot({"email": "nobody@example.test"})
    assert state.change_email_error == ""
    assert state.mail_success.startswith("If an account uses this address")

    state.load_forgot_page()
    assert state.mail_success == ""


def test_a_link_opens_its_page_and_only_the_button_uses_it(session, server, state) -> None:
    register_user(session=session, email="alice@example.test", username="alice", password=PASSWORD)
    _sign_in(state, session)
    _run(state, state.send_confirmation())
    link = mailed_link(server.last_to("alice@example.test"))

    _visit(state, link.removeprefix("https://hub.example.test"))
    state.auth_session_token, token = "", state.auth_session_token
    state.sync_auth_state()
    state.auth_session_token = token
    state.load_confirm_page()
    assert state.is_authenticated  # the header knows who is signed in
    assert (state.link_state, state.link_username, state.link_email) == (
        "open",
        "alice",
        "alice@example.test",
    )
    state.submit_confirmation()
    assert (state.link_state, state.link_error) == ("done", "")
    state.submit_confirmation()
    assert state.link_state == "invalid"
    state.load_confirm_page()
    assert (state.link_state, state.link_username, state.link_email) == ("invalid", "", "")


def test_the_reset_page_keeps_the_link_when_the_password_is_refused(session, server, state) -> None:
    register_user(session=session, email="alice@example.test", username="alice", password=PASSWORD)
    _visit(state, "/forgot-password")
    state.submit_forgot({"email": "alice@example.test"})
    link = mailed_link(server.last_to("alice@example.test"))

    _visit(state, link.removeprefix("https://hub.example.test"))
    state.load_reset_page()
    state.submit_reset({"password": "short"})
    assert state.link_state == "open"
    assert state.new_password_error == "Password must be at least 8 characters long."
    _sign_in(state, session)
    _visit(state, link.removeprefix("https://hub.example.test"))
    state.submit_reset({"password": "another horse battery staple"})
    assert (state.link_state, state.new_password_error) == ("done", "")
    assert not state.is_authenticated  # the header offers to log in again


def test_too_many_guesses_are_reported_on_the_page(session, state) -> None:
    _visit(state, "/reset-password#guess")
    for _ in range(21):
        state.submit_reset({"password": PASSWORD})
    assert state.link_error.startswith("Too many attempts.")


def test_the_state_shares_the_session_of_the_site() -> None:
    assert AccountEmailState.get_parent_state() is AuthState
