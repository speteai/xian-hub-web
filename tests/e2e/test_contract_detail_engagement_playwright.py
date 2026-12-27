from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.smtp_server import MailServer, mailed_link

pytestmark = [pytest.mark.playwright, pytest.mark.timeout(120)]


def test_contract_detail_inline_engagement_needs_a_login_and_a_confirmed_address(
    page: Page,
    live_server_url: str,
    mail_server: MailServer,
) -> None:
    page.goto(f"{live_server_url}/contracts/escrow")

    engagement_panel = page.locator('[data-testid="contract-engagement-panel"]')
    star_toggle = page.locator('[data-testid="contract-star-toggle"]')
    detail_header = page.locator('[data-testid="contract-detail-header"]')

    expect(engagement_panel).to_be_visible()
    expect(engagement_panel).to_contain_text("Log in to save favorites and rate this contract.")
    expect(detail_header).to_contain_text("2 total stars")

    engagement_panel.get_by_role("button", name="Log in to star and rate").click()
    page.get_by_role("link", name="Create one").click()

    register_form = page.locator('[data-testid="register-form"]')
    expect(register_form).to_be_visible()

    register_form.locator('input[name="username"]').fill("gina_builder")
    register_form.locator('input[name="email"]').fill("gina@example.com")
    register_form.locator('input[name="display_name"]').fill("Gina Builder")
    register_form.locator('input[name="password"]').fill("correct horse battery staple")
    register_form.get_by_role("button", name="Create account").click()

    expect(page).to_have_url(f"{live_server_url}/contracts/escrow")
    expect(engagement_panel).to_contain_text("Open the link in the mail to gina@example.com")
    expect(star_toggle).to_have_count(0)

    link = mailed_link(mail_server.last_to("gina@example.com"))
    for _ in range(2):  # a mail scanner opens links, but it presses no buttons
        scanner = page.context.new_page()
        scanner.goto(link)
        expect(scanner.locator('[data-testid="confirm-page"]')).to_contain_text("@gina_builder")
        scanner.close()
    page.goto(link)
    page.get_by_role("button", name="Confirm address").click()
    expect(page.locator('[data-testid="confirm-done"]')).to_be_visible()
    page.goto(link)
    page.reload()
    expect(page.locator('[data-testid="confirm-invalid"]')).to_be_visible()

    page.goto(f"{live_server_url}/contracts/escrow")
    expect(engagement_panel).to_contain_text("Choose a score from 1 to 5.")

    star_toggle.click()
    expect(engagement_panel).to_contain_text("Saved to favorites.")
    expect(detail_header).to_contain_text("3 total stars")

    page.locator('[data-testid="contract-rating-option-4"]').click()

    expect(engagement_panel).to_contain_text("Rating saved.")
    expect(engagement_panel).to_contain_text("Your rating: 4/5")
    expect(detail_header).to_contain_text("4.3 avg")
    expect(detail_header).to_contain_text("3 ratings")
