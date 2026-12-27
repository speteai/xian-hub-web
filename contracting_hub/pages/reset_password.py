"""The page behind the link in a password mail."""

from __future__ import annotations

import reflex as rx

from contracting_hub.components import app_shell, once_loaded, page_loading_state
from contracting_hub.components.auth_form import auth_card, auth_field, auth_notice
from contracting_hub.components.primitives import link_button
from contracting_hub.states import AccountEmailState
from contracting_hub.utils.meta import FORGOT_PASSWORD_ROUTE, LOGIN_ROUTE, RESET_PASSWORD_ROUTE

ROUTE = RESET_PASSWORD_ROUTE
ON_LOAD = AccountEmailState.load_reset_page


def index() -> rx.Component:
    """Render the form for the new password while the link works."""
    state = AccountEmailState
    return app_shell(
        once_loaded(
            rx.match(
                state.link_state,
                (
                    "open",
                    auth_card(
                        auth_field(
                            form="reset",
                            label="New password",
                            name="password",
                            input_type="password",
                            autocomplete="new-password",
                            error=state.new_password_error,
                            helper="At least 8 characters.",
                        ),
                        form="reset",
                        title="Choose a new password",
                        intro=rx.fragment(
                            "For the account ",
                            rx.el.b("@", state.link_username),
                            ". Saving it logs out every device.",
                        ),
                        submit_label="Save password",
                        error=state.link_error,
                        on_submit=state.submit_reset,
                        switch_prompt="Remembered the old one?",
                        switch_label="Log in",
                        switch_href=LOGIN_ROUTE,
                    ),
                ),
                (
                    "done",
                    auth_notice(
                        "Password changed",
                        "Every device is logged out. Log in with the new password.",
                        link_button("Log in", LOGIN_ROUTE, primary=True),
                        test_id="reset-done",
                    ),
                ),
                auth_notice(
                    "This link doesn't work any more",
                    "It was used already or is older than an hour. Your password did not change "
                    "by opening it.",
                    link_button("Ask for a new link", FORGOT_PASSWORD_ROUTE, primary=True),
                    test_id="reset-invalid",
                ),
            ),
            page_loading_state(title="Loading", body="Checking the link.", test_id="reset-loading"),
        ),
        section="account",
    )


__all__ = ["ON_LOAD", "ROUTE", "index"]
