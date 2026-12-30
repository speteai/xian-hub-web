"""Signing in and out, mailed links and the profile, as a browser without scripts sees them."""

import pytest
from sqlmodel import select
from starlette.testclient import TestClient

from contracting_hub.app import app
from contracting_hub.config import get_settings
from contracting_hub.models import User, UserRole, UserStatus
from contracting_hub.services import mail
from contracting_hub.services.auth import logout_user, register_user
from contracting_hub.web import account
from tests.integration.conftest import PASSWORD, words
from tests.smtp_server import mailed_link

ALICE = {"email": "alice@example.test", "username": "alice_b", "password": PASSWORD}


def _token(server, address: str, subject: str = "") -> str:
    link = mailed_link(server.last_to(address, subject=subject))
    assert link.startswith("https://hub.example.test/")
    return link.partition("#")[2]


def test_registering_signs_in_and_mails_a_link_that_only_the_button_uses(
    client, mail_server
) -> None:
    home = client.post("/register", data={**ALICE, "next": "/contracts/escrow"})
    assert home.url.path == "/contracts/escrow"
    assert "Check your mail to confirm your address." in words(home)
    assert "Open the link in the mail to alice@example.test" in words(home)
    assert "Check your mail" not in words(client.get("/contracts/escrow"))  # said once

    token = _token(mail_server, "alice@example.test")
    assert "Checking the link…" in words(client.get("/confirm-email"))
    for _ in range(2):
        opened = client.post("/confirm-email", data={"token": token, "step": "check"})
        assert "@alice_b" in words(opened, "confirm-page")
    assert "Address confirmed" in words(client.post("/confirm-email", data={"token": token}))
    assert "doesn't work any more" in words(client.post("/confirm-email", data={"token": token}))
    assert "Choose a score from 1 to 5." in words(client.get("/contracts/escrow"))


def test_every_form_can_be_opened_on_its_own(client) -> None:
    assert 'name="next" value="/browse"' in client.get("/register?next=/browse").text
    assert client.get("/forgot-password").status_code == 200
    waiting = client.get("/reset-password")
    assert "data-opens-link" in waiting.text and "Choose a new password" in waiting.text


def test_a_refused_registration_keeps_what_was_typed_except_the_password(client) -> None:
    answer = client.post("/register", data={**ALICE, "username": "alice", "next": "/developers"})
    assert answer.status_code == 422
    assert 'id="register-username-error"' in answer.text
    assert 'value="alice@example.test"' in answer.text
    assert 'name="next" value="/developers"' in answer.text
    assert PASSWORD not in answer.text


def test_registering_works_without_mail_settings(client, monkeypatch) -> None:
    monkeypatch.setenv("CONTRACTING_HUB_ENV", "production")
    get_settings.cache_clear()
    client.base_url = "https://hub.test"
    home = client.post("/register", data=ALICE)
    assert "Check your mail" not in words(home) and "Account menu" in home.text
    said = words(client.get("/contracts/escrow"), "contract-engagement-panel")
    assert "This hub can't send mail yet." in said and "Missing:" not in said


def test_only_administrators_read_which_mail_settings_are_missing(admin, monkeypatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("CONTACT_EMAIL_FROM", "")
    get_settings.cache_clear()
    assert "Missing: CONTACT_EMAIL_FROM" in words(admin.get("/settings/profile"))
    assert "Missing" not in words(TestClient(app).get("/forgot-password"), "forgot-unavailable")


def test_signing_in_leads_back_and_out_again(client, catalog_db) -> None:
    register_user(session=catalog_db, **ALICE)
    guarded = client.get("/settings/profile")
    assert str(guarded.url) == "http://hub.test/login?next=%2Fsettings%2Fprofile"

    wrong = client.post("/login", data={"email": ALICE["email"], "password": "wrong"})
    assert wrong.status_code == 422 and "invalid" in words(wrong, "login-form").lower()
    assert 'value="alice@example.test"' in wrong.text

    credentials = {"email": ALICE["email"], "password": PASSWORD, "next": "/settings/profile"}
    signed_in = client.post("/login", data=credentials)
    assert signed_in.url.path == "/settings/profile"
    assert client.get("/login").url.path == "/"  # nothing left to sign in to

    assert client.post("/logout", data={"next": "/browse"}).url.path == "/browse"
    assert "Account menu" not in client.get("/").text
    client.post("/login", data=credentials)
    assert client.post("/logout", data={"next": "/settings/profile"}).url.path == "/"


@pytest.mark.parametrize("elsewhere", ["https://evil.test", "//evil.test", "/\\evil.test", ""])
def test_signing_in_never_leads_to_another_site(erin, elsewhere) -> None:
    data = {"email": "erin@example.test", "password": PASSWORD, "next": elsewhere}
    answer = erin.post("/login", data=data, follow_redirects=False)
    assert answer.headers["location"] == "/"


def test_the_session_cookie_is_out_of_reach_for_scripts(client, catalog_db, monkeypatch) -> None:
    register_user(session=catalog_db, **ALICE)
    monkeypatch.setenv("CONTRACTING_HUB_ENV", "production")
    get_settings.cache_clear()
    answer = client.post("/login", data=ALICE, follow_redirects=False)
    session, *_ = answer.headers.get_list("set-cookie")
    assert session.startswith("contracting_hub_session=")
    for attribute in ("HttpOnly", "SameSite=lax", "Secure", "Max-Age=2592000"):
        assert attribute in session


def test_failed_guesses_count_per_browser(client, catalog_db) -> None:
    register_user(session=catalog_db, **ALICE)
    client.get("/login")
    for number in range(21):
        guess = {"email": f"guess-{number}@example.test", "password": "wrong"}
        answer = client.post("/login", data=guess)
    assert "Too many attempts." in words(answer)

    neighbour = TestClient(app, base_url="http://hub.test")
    neighbour.get("/login")
    assert "Account menu" in neighbour.post("/login", data=ALICE).text


def test_a_forgotten_password_is_replaced_and_every_device_logged_out(
    client, erin, mail_server
) -> None:
    visitor = TestClient(app, base_url="http://hub.test")
    assert "Enter a valid email address." in words(
        visitor.post("/forgot-password", data={"email": "nonsense"})
    )
    answers = {
        words(visitor.post("/forgot-password", data={"email": address}), "forgot-sent")
        for address in ("nobody@example.test", "erin@example.test")
    }
    assert len(answers) == 1 and answers.pop().startswith("If an account uses this address")

    token = _token(mail_server, "erin@example.test")
    opened = visitor.post("/reset-password", data={"token": token, "step": "check"})
    assert "@erin" in words(opened, "reset-page")
    short = visitor.post("/reset-password", data={"token": token, "password": "short"})
    assert short.status_code == 422
    assert "Password must be at least 8 characters long." in words(short, "reset-page")
    new = "another horse battery staple"
    done = visitor.post("/reset-password", data={"token": token, "password": new})
    assert "Password changed" in words(done)
    assert erin.get("/settings/profile").url.path == "/login"


def test_guessing_links_is_limited(client) -> None:
    for _ in range(21):
        answer = client.post("/reset-password", data={"token": "guess", "password": PASSWORD})
    assert "Too many attempts." in answer.text or "doesn't work any more" in words(answer)


def test_a_profile_is_saved_and_errors_stand_at_their_field(erin) -> None:
    saved = erin.post("/settings/profile", data={"username": " Erin_New ", "bio": "One\r\nTwo"})
    assert "Profile updated." in words(saved, "profile-settings-form")
    assert 'value="erin_new"' in saved.text and "One\nTwo</textarea>" in saved.text
    assert "One" in words(erin.get("/developers/erin_new"))

    wrong = erin.post("/settings/profile", data={"username": "alice", "display_name": "Erin X"})
    assert wrong.status_code == 422
    assert 'id="profile-username-error"' in wrong.text and 'value="Erin X"' in wrong.text


@pytest.mark.parametrize("ended", ["logged out elsewhere", "account disabled"])
def test_an_action_after_the_session_ended_says_so(erin, catalog_db, ended) -> None:
    if ended == "account disabled":
        user = catalog_db.exec(select(User).where(User.email == "erin@example.test")).one()
        user.status = UserStatus.DISABLED
        catalog_db.commit()
    else:
        token = erin.cookies["contracting_hub_session"]
        logout_user(session=catalog_db, session_token=token)
    answer = erin.post(
        "/settings/profile",
        data={"username": "mallory"},
        headers={"referer": "http://hub.test/settings/profile"},
    )
    assert str(answer.url) == "http://hub.test/login?next=%2Fsettings%2Fprofile"
    assert "Your session has ended. Log in again." in words(answer)
    assert "contracting_hub_session" not in erin.cookies
    assert erin.get("/developers/mallory").status_code == 404


def test_a_new_address_waits_for_its_confirmation(erin, mail_server) -> None:
    def change(email: str, password: str):
        return erin.post("/settings/profile/email", data={"email": email, "password": password})

    assert "Enter a valid email address." in words(change("nonsense", PASSWORD), "email-section")
    refused = change("new@example.test", "wrong")
    assert "This is not your current password." in words(refused, "email-section")
    assert 'value="new@example.test"' in refused.text
    assert erin.get("/settings/profile/email").url.path == "/settings/profile"
    assert "Your address stays as it is." in words(change("erin@example.test", PASSWORD))

    sent = words(change("new@example.test", PASSWORD), "email-section")
    assert "Sent to new@example.test. The link works for 24 hours." in sent
    assert "erin@example.test is confirmed" in sent
    erin.post("/confirm-email", data={"token": _token(mail_server, "new@example.test")})
    assert "new@example.test is confirmed" in words(erin.get("/settings/profile"), "email-section")


def test_mailing_again_reports_success_a_refusal_and_silence(
    client, catalog_db, mail_server, monkeypatch
) -> None:
    register_user(session=catalog_db, **ALICE)
    client.post("/login", data=ALICE)

    def again() -> str:
        return words(client.post("/account/confirmation-mail", data={"next": "/contracts/escrow"}))

    assert "Sent to alice@example.test. The link works for 24 hours." in again()
    mail_server.answers["RCPT"] = b"550 no"
    assert "The mail could not be sent." in again()

    monkeypatch.setattr(mail, "SMTP_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(account, "MAIL_WAIT_SECONDS", 0.1)
    mail_server.hanging = True
    assert "The mail could not be sent." in again()


def test_mailing_again_too_often_is_refused_with_the_reason(
    client, catalog_db, mail_server
) -> None:
    register_user(session=catalog_db, **ALICE)
    client.post("/login", data=ALICE)
    for _ in range(4):
        page = client.post("/account/confirmation-mail", data={"next": "/contracts/escrow"})
    assert 'data-testid="mail-error"' in page.text and "Too many attempts." in words(page)


def test_mailing_again_after_confirming_elsewhere_sends_nothing(erin, mail_server) -> None:
    page = erin.post("/account/confirmation-mail", data={"next": "/contracts/escrow"})
    assert "Your address is confirmed." in words(page)
    assert "Choose a score from 1 to 5." in words(page)
    assert mail_server.mails == []


def test_stars_and_ratings_belong_to_one_account(erin) -> None:
    assert "Saved to favorites." in words(
        erin.post("/contracts/escrow/star", data={"next": "/contracts/escrow"})
    )
    page = erin.post("/contracts/escrow/rating", data={"next": "/contracts/escrow", "score": "3"})
    said = words(page)
    assert "Rating saved." in said and "Your rating: 3/5" in said
    assert "3 total stars" in said and "3 ratings" in said and "Starred" in said
    again = erin.post("/contracts/escrow/rating", data={"next": "/contracts/escrow", "score": "4"})
    assert "Rating updated." in words(again) and "3 ratings" in words(again)
    off = erin.post("/contracts/escrow/star", data={"next": "/contracts/escrow"})
    assert "Removed from favorites." in words(off) and "2 total stars" in words(off)


@pytest.mark.parametrize("score", ["9", "x", ""])
def test_an_impossible_score_is_refused(erin, score) -> None:
    page = erin.post("/contracts/vault/rating", data={"next": "/contracts/vault", "score": score})
    assert 'data-testid="contract-engagement-error"' in page.text
    assert "1 rating" in words(page)


def test_starring_needs_a_confirmed_address(client, catalog_db) -> None:
    register_user(session=catalog_db, **ALICE)
    client.post("/login", data=ALICE)
    page = client.post("/contracts/vault/star", data={"next": "/contracts/vault"})
    assert 'data-testid="contract-engagement-error"' in page.text
    assert "4 total stars" in words(page)


@pytest.mark.parametrize("role", [None, UserRole.USER])
def test_the_menu_names_the_account_and_hides_the_admin_workspace(erin, role) -> None:
    menu = words(erin.get("/"), "session-navigation")
    assert "@erin" in menu and "erin@example.test" in menu and "Admin workspace" not in menu
