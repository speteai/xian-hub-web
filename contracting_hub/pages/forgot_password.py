"""Ask for a mail with a link that sets a new password."""

from __future__ import annotations

import reflex as rx

from contracting_hub.components import app_shell, once_loaded, page_loading_state
from contracting_hub.components.auth_form import auth_card, auth_field, auth_notice
from contracting_hub.components.email_confirmation import mail_missing, terminal_note
from contracting_hub.components.primitives import link_button, message_banner
from contracting_hub.states import AccountEmailState
from contracting_hub.utils.meta import FORGOT_PASSWORD_ROUTE, LOGIN_ROUTE

ROUTE = FORGOT_PASSWORD_ROUTE
ON_LOAD = AccountEmailState.load_forgot_page


def index() -> rx.Component:
    """Render the form, or say that this hub has no mail account."""
    state = AccountEmailState
    return app_shell(
        once_loaded(
            rx.cond(
                state.can_send_mail,
                auth_card(
                    auth_field(
                        form="forgot",
                        label="Email",
                        name="email",
                        input_type="email",
                        autocomplete="email",
                        error=state.change_email_error,
                    ),
                    message_banner(state.mail_success, tone="success", test_id="forgot-sent"),
                    terminal_note(),
                    form="forgot",
                    title="Forgot your password?",
                    intro="We mail you a link to choose a new one.",
                    submit_label="Send link",
                    error=state.mail_error,
                    on_submit=state.submit_forgot,
                    switch_prompt="Remembered it?",
                    switch_label="Log in",
                    switch_href=LOGIN_ROUTE,
                ),
                auth_notice(
                    "Forgot your password?",
                    mail_missing("Until then a password can't be reset here."),
                    link_button("Log in", LOGIN_ROUTE, primary=True),
                    test_id="forgot-unavailable",
                ),
            ),
            page_loading_state(title="Loading", body="Preparing the form.", test_id="forgot-load"),
        ),
        section="account",
    )


__all__ = ["ON_LOAD", "ROUTE", "index"]
