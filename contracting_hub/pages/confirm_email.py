"""The page behind the link in a confirmation mail."""

from __future__ import annotations

import reflex as rx

from contracting_hub.components import app_shell, once_loaded, page_loading_state
from contracting_hub.components.auth_form import auth_card, auth_notice
from contracting_hub.components.primitives import link_button
from contracting_hub.states import AccountEmailState
from contracting_hub.utils.meta import (
    BROWSE_ROUTE,
    CONFIRM_EMAIL_ROUTE,
    HOME_ROUTE,
    PROFILE_SETTINGS_ROUTE,
)

ROUTE = CONFIRM_EMAIL_ROUTE
ON_LOAD = AccountEmailState.load_confirm_page


def index() -> rx.Component:
    """Ask before using the link: mail scanners open links, but they press no buttons."""
    state = AccountEmailState
    return app_shell(
        once_loaded(
            rx.match(
                state.link_state,
                (
                    "open",
                    auth_card(
                        form="confirm",
                        title="Confirm your address",
                        intro=rx.fragment(
                            "The account ",
                            rx.el.b("@", state.link_username),
                            " will use ",
                            rx.el.b(state.link_email, style={"overflowWrap": "anywhere"}),
                            ". Confirm only if both are yours.",
                        ),
                        submit_label="Confirm address",
                        error=state.link_error,
                        on_submit=state.submit_confirmation,
                        switch_prompt="Not your account?",
                        switch_label="Leave it unconfirmed",
                        switch_href=HOME_ROUTE,
                    ),
                ),
                (
                    "done",
                    auth_notice(
                        "Address confirmed",
                        "You can star and rate contracts now.",
                        link_button("Browse contracts", BROWSE_ROUTE, primary=True),
                        test_id="confirm-done",
                    ),
                ),
                auth_notice(
                    "This link doesn't work any more",
                    "It was used already, is older than a day, or a newer address replaced it. "
                    "Your profile settings show whether your address is confirmed, and send a "
                    "new link.",
                    link_button("Open profile settings", PROFILE_SETTINGS_ROUTE, primary=True),
                    test_id="confirm-invalid",
                ),
            ),
            page_loading_state(
                title="Loading", body="Checking the link.", test_id="confirm-loading"
            ),
        ),
        section="account",
    )


__all__ = ["ON_LOAD", "ROUTE", "index"]
