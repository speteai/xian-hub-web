"""Confirming an address and resetting a password, up to the mail that arrives."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
import sqlalchemy as sa
from reflex.model import ModelRegistry
from sqlmodel import Session, select

from contracting_hub.config import get_settings
from contracting_hub.models import (
    AuthSession,
    EmailToken,
    EmailTokenPurpose,
    User,
    UserStatus,
    utc_now,
)
from contracting_hub.services import account_email
from contracting_hub.services.account_email import (
    LINK_LIFETIMES,
    MAX_MAILS,
    confirm_email,
    find_open_link,
    load_email_status,
    request_confirmation,
    request_email_change,
    request_password_reset,
    reset_password,
)
from contracting_hub.services.auth import (
    AuthServiceError,
    AuthServiceErrorCode,
    login_user,
    register_user,
    resolve_current_user,
)
from contracting_hub.services.login_throttle import (
    ATTEMPT_WINDOW,
    MAX_ACCOUNT_FAILURES,
    MAX_CONNECTION_FAILURES,
)
from tests.smtp_server import mailed_link, running_mail_server

PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "another horse battery staple"
SITE = "https://hub.example.test"
CONFIRM, RESET = EmailTokenPurpose.CONFIRM, EmailTokenPurpose.RESET


@pytest.fixture
def server(monkeypatch):
    with running_mail_server() as server:
        for name, value in {
            "CONTRACTING_HUB_ENV": "production",
            "CONTRACTING_HUB_PUBLIC_URL": SITE,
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
    monkeypatch.setattr(account_email, "session_scope", lambda: Session(engine))
    with Session(engine) as session:
        yield session


@pytest.fixture
def alice(session) -> User:
    return register_user(
        session=session, email="alice@example.test", username="alice", password=PASSWORD
    )


@pytest.fixture
def bob(session) -> User:
    return register_user(
        session=session, email="bob@example.test", username="bob", password=PASSWORD
    )


def _last_token(server) -> str:
    return mailed_link(server.mails[-1][1]).partition("#")[2]


def _confirmation(server, session, user, **options) -> str:
    request_confirmation(session, user, **options).result(timeout=5)
    return _last_token(server)


def _change(server, session, user, email, **options) -> str:
    request_email_change(session, user, email=email, password=PASSWORD, **options).result(timeout=5)
    return _last_token(server)


def _reset(server, email, **options) -> str:
    request_password_reset(email, **options).result(timeout=5)
    return _last_token(server)


def _refusal(action, *args, **options) -> AuthServiceErrorCode:
    with pytest.raises(AuthServiceError) as refused:
        action(*args, **options)
    return refused.value.code


def _open_tokens(session) -> list[tuple[EmailTokenPurpose, str]]:
    return [(token.purpose, token.email) for token in session.exec(select(EmailToken))]


def test_the_mail_explains_itself_and_its_link_confirms_the_address(server, session, alice):
    token = _confirmation(server, session, alice)

    [(recipients, mail)] = server.mails
    assert recipients == ["alice@example.test"]
    assert mailed_link(mail) == f"{SITE}/confirm-email#{token}"
    text = mail.get_content()
    assert "Hello @alice" in text and "within 24 hours" in text
    assert "You get this mail because" in text and "just ignore it" in text
    assert load_email_status(session, alice).confirmed is False
    assert load_email_status(session, alice).link_sent is True

    confirm_email(session, token)

    session.refresh(alice)
    assert alice.email_confirmed_at is not None
    assert load_email_status(session, alice).awaited_address is None
    assert request_confirmation(session, alice) is None


def test_the_database_holds_only_the_hash_of_a_link(server, session, alice, tmp_path):
    token = _confirmation(server, session, alice)

    assert token.encode() not in (tmp_path / "hub.db").read_bytes()


def test_looking_at_a_link_does_not_use_it(server, session, alice):
    token = _confirmation(server, session, alice)

    for _ in range(3):
        link = find_open_link(session, token, CONFIRM)
        assert (link.username, link.email) == ("alice", "alice@example.test")
    confirm_email(session, token)
    assert find_open_link(session, token, CONFIRM) is None


def test_a_link_works_once(server, session, alice):
    token = _confirmation(server, session, alice)
    confirm_email(session, token)
    assert _refusal(confirm_email, session, token) is AuthServiceErrorCode.INVALID_LINK

    token = _reset(server, "alice@example.test")
    reset_password(session, token, NEW_PASSWORD)
    assert _refusal(reset_password, session, token, PASSWORD) is AuthServiceErrorCode.INVALID_LINK


@pytest.mark.parametrize("purpose", [CONFIRM, RESET])
def test_a_link_ends_with_its_lifetime(server, session, alice, purpose):
    now = utc_now()
    if purpose is CONFIRM:
        token = _confirmation(server, session, alice, now=now)
    else:
        token = _reset(server, "alice@example.test", now=now)
    end = now + LINK_LIFETIMES[purpose]

    assert find_open_link(session, token, purpose, now=end - timedelta(seconds=1)) is not None
    assert find_open_link(session, token, purpose, now=end) is None
    if purpose is CONFIRM:
        assert load_email_status(session, alice, now=end).link_sent is False


@pytest.mark.parametrize("change", [lambda t: t[:-1], str.swapcase, lambda t: ""])
def test_a_changed_link_is_worth_nothing(server, session, alice, change):
    token = change(_confirmation(server, session, alice))
    assert _refusal(confirm_email, session, token) is AuthServiceErrorCode.INVALID_LINK


def test_a_link_serves_only_its_purpose(server, session, alice):
    invalid = AuthServiceErrorCode.INVALID_LINK
    confirmation = _confirmation(server, session, alice)
    assert _refusal(reset_password, session, confirmation, NEW_PASSWORD) is invalid
    assert _refusal(confirm_email, session, _reset(server, alice.email)) is invalid


def test_a_link_changes_only_its_own_account(server, session, alice, bob):
    token = _confirmation(server, session, alice)

    confirm_email(session, token)

    session.refresh(bob)
    assert bob.email_confirmed_at is None


def test_links_of_a_disabled_account_do_nothing(server, session, alice):
    confirmation = _confirmation(server, session, alice)
    reset = _reset(server, "alice@example.test")
    alice.status = UserStatus.DISABLED
    session.commit()

    assert _refusal(confirm_email, session, confirmation) is AuthServiceErrorCode.INVALID_LINK
    assert _refusal(reset_password, session, reset, NEW_PASSWORD) is (
        AuthServiceErrorCode.INVALID_LINK
    )
    request_password_reset("alice@example.test").result(timeout=5)
    assert len(server.mails) == 2


def test_a_new_address_counts_only_after_its_link(server, session, alice):
    confirm_email(session, _confirmation(server, session, alice))

    token = _change(server, session, alice, "New@Example.test")

    assert server.mails[-1][0] == ["new@example.test"]
    assert (alice.email, alice.email_confirmed_at is None) == ("alice@example.test", False)
    status = load_email_status(session, alice)
    assert (status.confirmed, status.awaited_address) == (True, "new@example.test")

    confirm_email(session, token)
    session.refresh(alice)
    assert (alice.email, alice.email_confirmed_at is None) == ("new@example.test", False)
    assert load_email_status(session, alice).awaited_address is None


def test_sending_again_goes_to_the_address_that_was_entered_last(server, session, alice):
    typo = _confirmation(server, session, alice)
    _change(server, session, alice, "new@example.test")

    again = _confirmation(server, session, alice)

    assert server.mails[-1][0] == ["new@example.test"]
    assert _refusal(confirm_email, session, typo) is AuthServiceErrorCode.INVALID_LINK
    # A slow first mail still works after a second one was sent to the same address.
    assert find_open_link(session, again, CONFIRM) is not None
    assert len(_open_tokens(session)) == 2


def test_entering_the_confirmed_address_drops_an_open_change(server, session, alice):
    confirm_email(session, _confirmation(server, session, alice))
    token = _change(server, session, alice, "typo@example.test")

    sent = request_email_change(
        session, alice, email="alice@example.test", password=PASSWORD, now=utc_now()
    )

    assert sent is None
    assert load_email_status(session, alice).awaited_address is None
    assert _refusal(confirm_email, session, token) is AuthServiceErrorCode.INVALID_LINK


def test_sending_again_never_uses_a_link_of_another_account_or_purpose(server, session, alice, bob):
    _change(server, session, bob, "bob-new@example.test")
    _reset(server, "alice@example.test")

    status = load_email_status(session, alice)
    assert (status.awaited_address, status.link_sent) == ("alice@example.test", False)
    _confirmation(server, session, alice)
    assert server.mails[-1][0] == ["alice@example.test"]


def test_confirming_voids_the_other_confirmation_links(server, session, alice):
    first = _confirmation(server, session, alice)
    confirm_email(session, _confirmation(server, session, alice))

    assert find_open_link(session, first, CONFIRM) is None


def test_an_address_change_needs_the_password_and_counts_wrong_ones(server, session, alice):
    def change(password):
        return _refusal(
            request_email_change, session, alice, email="new@example.test", password=password
        )

    for _ in range(MAX_ACCOUNT_FAILURES):
        assert change("wrong password") is AuthServiceErrorCode.INVALID_CREDENTIALS
    assert change(PASSWORD) is AuthServiceErrorCode.TOO_MANY_ATTEMPTS
    assert server.mails == []


def test_the_address_of_another_account_is_refused_even_at_the_last_moment(
    server, session, alice, bob
):
    taken = _refusal(
        request_email_change, session, alice, email="bob@example.test", password=PASSWORD
    )
    assert taken is AuthServiceErrorCode.DUPLICATE_EMAIL

    token = _change(server, session, alice, "carol@example.test")
    register_user(session=session, email="carol@example.test", username="carol", password=PASSWORD)

    assert _refusal(confirm_email, session, token) is AuthServiceErrorCode.DUPLICATE_EMAIL
    session.refresh(alice)
    assert (alice.email, alice.email_confirmed_at) == ("alice@example.test", None)


def test_one_mailbox_cannot_hide_behind_a_second_spelling(server, session, alice):
    for address in ("x<alice@example.test>", "(x)alice@example.test"):
        assert (
            _refusal(
                register_user, session=session, email=address, username="mallory", password=PASSWORD
            )
            is AuthServiceErrorCode.INVALID_EMAIL
        )
        assert (
            _refusal(request_email_change, session, alice, email=address, password=PASSWORD)
            is AuthServiceErrorCode.INVALID_EMAIL
        )


def test_an_old_account_with_an_unusable_address_can_enter_another(server, session, alice):
    alice.email = "x<alice@example.test>"
    session.commit()

    with pytest.raises(AuthServiceError) as refused:
        request_confirmation(session, alice)
    assert (refused.value.code, refused.value.field) == (AuthServiceErrorCode.INVALID_EMAIL, "form")
    request_password_reset("x<alice@example.test>").exception(timeout=5)
    assert server.mails == []

    login_user(session=session, email="x<alice@example.test>", password=PASSWORD)
    confirm_email(session, _change(server, session, alice, "alice@example.test"))
    session.refresh(alice)
    assert alice.email == "alice@example.test"


def test_a_reset_ends_every_session_and_voids_the_other_links(server, session, alice, bob):
    sessions = [
        login_user(session=session, email=email, password=PASSWORD).session_token
        for email in ("alice@example.test", "alice@example.test", "bob@example.test")
    ]
    change = _change(server, session, alice, "new@example.test")
    first = _reset(server, "alice@example.test")
    second = _reset(server, " Alice@Example.test ")
    assert "ignore it" in server.mails[-1][1].get_content()
    bobs = _confirmation(server, session, bob)

    reset_password(session, second, NEW_PASSWORD)

    assert [resolve_current_user(session=session, session_token=t) is None for t in sessions] == [
        True,
        True,
        False,
    ]
    assert len(session.exec(select(AuthSession)).all()) == 1
    assert find_open_link(session, first, RESET) is None
    assert find_open_link(session, change, CONFIRM) is None
    assert find_open_link(session, bobs, CONFIRM) is not None
    assert (
        _refusal(login_user, session=session, email="alice@example.test", password=PASSWORD)
        is AuthServiceErrorCode.INVALID_CREDENTIALS
    )
    login_user(session=session, email="alice@example.test", password=NEW_PASSWORD)
    # The mail reached the owner of the address, so that is confirmed as well.
    session.refresh(alice)
    assert (alice.email, alice.email_confirmed_at is None) == ("alice@example.test", False)


def test_a_refused_password_leaves_the_link_usable(server, session, alice):
    token = _reset(server, "alice@example.test")

    assert (
        _refusal(reset_password, session, token, "short") is AuthServiceErrorCode.INVALID_PASSWORD
    )
    reset_password(session, token, NEW_PASSWORD)


def test_confirming_an_address_keeps_the_reset_link_that_went_to_it(server, session, alice):
    reset = _reset(server, "alice@example.test")
    confirm_email(session, _confirmation(server, session, alice))
    assert find_open_link(session, reset, RESET) is not None

    confirm_email(session, _change(server, session, alice, "new@example.test"))
    assert find_open_link(session, reset, RESET) is None


def test_a_reset_lets_the_owner_in_after_too_many_failed_logins(server, session, alice):
    for _ in range(MAX_ACCOUNT_FAILURES):
        _refusal(login_user, session=session, email=alice.email, password="wrong password")

    reset_password(session, _reset(server, "alice@example.test"), NEW_PASSWORD)

    login_user(session=session, email="alice@example.test", password=NEW_PASSWORD)


def test_asking_for_a_reset_never_tells_whether_the_account_exists(
    server, session, alice, monkeypatch
):
    jobs = []
    monkeypatch.setattr(account_email.OUTBOX, "submit", jobs.append)
    monkeypatch.setattr(account_email, "session_scope", None)  # not even a query before the answer

    for email in ("alice@example.test", "nobody@example.test"):
        for _ in range(MAX_MAILS + 1):
            assert request_password_reset(email) is None
    assert len(jobs) == 2 * (MAX_MAILS + 1)


def test_an_unknown_address_gets_no_mail(server, session, alice):
    request_password_reset("nobody@example.test").result(timeout=5)
    assert server.mails == []
    assert _open_tokens(session) == []


def test_mails_are_limited_per_account_and_per_address(server, session, alice, bob):
    now = utc_now()
    for _ in range(MAX_MAILS):
        request_confirmation(session, alice, now=now)
    limited = AuthServiceErrorCode.TOO_MANY_ATTEMPTS
    assert _refusal(request_confirmation, session, alice, now=now) is limited
    # Another address does not help, nor does another account.
    options = {"password": PASSWORD, "now": now}
    assert (
        _refusal(request_email_change, session, alice, email="new@example.test", **options)
        is limited
    )
    for index in range(MAX_MAILS):
        reserved = register_user(
            session=session,
            email=f"user{index}@example.test",
            username=f"user{index}",
            password=PASSWORD,
        )
        request_email_change(session, reserved, email="victim@example.test", **options)
    assert (
        _refusal(request_email_change, session, bob, email="victim@example.test", **options)
        is limited
    )
    assert len(server.wait_for(2 * MAX_MAILS)) == 2 * MAX_MAILS
    # Waiting is enough.
    assert request_confirmation(session, alice, now=now + ATTEMPT_WINDOW) is not None


def test_reset_mails_are_limited_without_a_word(server, session, alice):
    now = utc_now()
    for _ in range(MAX_MAILS + 2):
        request_password_reset("alice@example.test", now=now).result(timeout=5)

    assert len(server.mails) == MAX_MAILS
    # Whoever asked so often cannot keep the owner from using the mails that arrived.
    reset_password(session, mailed_link(server.mails[0][1]).partition("#")[2], NEW_PASSWORD)


@pytest.mark.parametrize(
    "action",
    [
        lambda session, user, c: request_confirmation(session, user, connection_id=c),
        lambda session, user, c: request_email_change(
            session, user, email="new@example.test", password="wrong", connection_id=c
        ),
        lambda session, user, c: request_password_reset("nobody@example.test", connection_id=c),
        lambda session, user, c: confirm_email(session, "guess", connection_id=c),
        lambda session, user, c: reset_password(session, "guess", "short", connection_id=c),
    ],
)
def test_every_form_counts_towards_the_limit_of_the_connection(session, alice, action):
    codes = []
    for _ in range(MAX_CONNECTION_FAILURES + 1):
        try:
            action(session, alice, "c")
            codes.append(None)
        except AuthServiceError as error:
            codes.append(error.code)

    assert codes[-1] is AuthServiceErrorCode.TOO_MANY_ATTEMPTS
    refused = _refusal(
        login_user,
        session=session,
        email="alice@example.test",
        password=PASSWORD,
        connection_id="c",
    )
    assert refused is AuthServiceErrorCode.TOO_MANY_ATTEMPTS


def test_without_mail_settings_every_request_says_so(server, session, alice, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "")
    get_settings.cache_clear()

    unavailable = AuthServiceErrorCode.MAIL_UNAVAILABLE
    assert _refusal(request_confirmation, session, alice) is unavailable
    assert _refusal(request_password_reset, "alice@example.test") is unavailable
    assert _open_tokens(session) == []


def test_expired_links_are_cleaned_up(server, session, alice, bob):
    now = utc_now()
    _confirmation(server, session, alice, now=now - timedelta(days=2))

    _confirmation(server, session, bob, now=now)

    assert _open_tokens(session) == [(CONFIRM, "bob@example.test")]


def test_one_link_used_from_many_places_at_once_works_once(server, session, alice, tmp_path):
    token = _reset(server, "alice@example.test")
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'hub.db'}")

    def use(_) -> bool:
        with Session(engine) as other:
            try:
                reset_password(other, token, NEW_PASSWORD)
            except AuthServiceError:
                return False
            return True

    with ThreadPoolExecutor(8) as threads:
        assert sum(threads.map(use, range(8))) == 1
