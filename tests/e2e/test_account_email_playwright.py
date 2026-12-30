from __future__ import annotations

import pytest
from playwright.sync_api import Browser, Page, expect

from contracting_hub.utils.meta import FORGOT_PASSWORD_ROUTE, LOGIN_ROUTE, PROFILE_SETTINGS_ROUTE
from tests.smtp_server import MailServer, mailed_link

pytestmark = [pytest.mark.playwright, pytest.mark.timeout(120)]

PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "another horse battery staple"


def _log_in(page: Page, live_server_url: str, email: str, password: str) -> None:
    page.goto(f"{live_server_url}{LOGIN_ROUTE}")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(password)
    page.locator('[data-testid="login-form"]').get_by_role("button", name="Log in").click()


def test_an_account_changes_its_address_and_resets_its_password(
    page: Page, browser: Browser, live_server_url: str, mail_server: MailServer
) -> None:
    page.goto(f"{live_server_url}/register")
    page.get_by_label("Username").fill("henry_builder")
    page.get_by_label("Email").fill("henry@example.test")
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.locator('[data-testid="register-form"]').get_by_role("button").click()
    expect(page.get_by_text("Check your mail to confirm your address.")).to_be_visible()

    page.goto(f"{live_server_url}{PROFILE_SETTINGS_ROUTE}")
    section = page.locator('[data-testid="email-section"]')
    expect(section).to_contain_text("henry@example.test is not confirmed yet.")
    section.get_by_label("New email").fill("henry2@example.test")
    section.get_by_label("Current password").fill("a wrong password")
    section.get_by_role("button", name="Change address").click()
    expect(section).to_contain_text("This is not your current password.")
    section.get_by_label("Current password").fill(PASSWORD)
    section.get_by_role("button", name="Change address").click()
    expect(section).to_contain_text("Sent to henry2@example.test.")

    other = browser.new_page()
    other.goto(mailed_link(mail_server.last_to("henry2@example.test")))
    other.get_by_role("button", name="Confirm address").click()
    expect(other.locator('[data-testid="confirm-done"]')).to_be_visible()
    page.reload()
    expect(section).to_contain_text("henry2@example.test is confirmed.")

    answers = []
    for email in ("nobody@example.test", "henry2@example.test"):
        other.goto(f"{live_server_url}{LOGIN_ROUTE}")
        other.get_by_role("link", name="Forgot your password?").click()
        expect(other).to_have_url(f"{live_server_url}{FORGOT_PASSWORD_ROUTE}")
        other.get_by_label("Email").fill(email)
        other.get_by_role("button", name="Send link").click()
        answers.append(other.locator('[data-testid="forgot-sent"]').inner_text())
    assert answers[0] == answers[1]
    assert not any("nobody@example.test" in recipients for recipients, _ in mail_server.mails)

    mail = mail_server.last_to("henry2@example.test", subject="Choose a new password")
    other.goto(mailed_link(mail))
    expect(other.locator('[data-testid="reset-page"]')).to_contain_text("@henry_builder")
    other.get_by_role("textbox", name="New password").fill(NEW_PASSWORD)
    other.get_by_role("button", name="Save password").click()
    expect(other.locator('[data-testid="reset-done"]')).to_be_visible()

    # The open page of the first browser has lost its session.
    page.get_by_role("button", name="Save profile").click()
    expect(page.locator('[data-testid="login-form"]')).to_be_visible()
    expect(page.get_by_role("status")).to_contain_text("Your session has ended. Log in again.")
    _log_in(other, live_server_url, "henry2@example.test", PASSWORD)
    expect(other.locator('[data-testid="login-form"]')).to_contain_text("invalid")
    _log_in(other, live_server_url, "henry2@example.test", NEW_PASSWORD)
    expect(other.get_by_role("button", name="Account menu")).to_be_visible()
    other.close()
