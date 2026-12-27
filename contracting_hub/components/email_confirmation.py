"""What an account sees until its email address is confirmed."""

from __future__ import annotations

import reflex as rx

from contracting_hub.components.primitives import message_banner
from contracting_hub.states import AccountEmailState


def mail_missing(consequence: str) -> rx.Component:
    """Say that this hub has no mail account; administrators read what to set."""
    state = AccountEmailState
    return rx.el.div(
        rx.el.p("This hub can't send mail yet. ", consequence),
        rx.cond(
            state.mail_problem != "",
            rx.el.p("Missing: ", state.mail_problem, class_name="hub-mono"),
        ),
        class_name="hub-stack hub-small hub-muted",
        style={"--hub-gap": ".4rem"},
        custom_attrs={"data-testid": "mail-missing"},
    )


def terminal_note() -> rx.Component:
    """Tell a developer where the mail is."""
    return rx.cond(
        AccountEmailState.prints_mail,
        rx.el.p(
            "Development server: mails appear in its terminal.", class_name="hub-small hub-muted"
        ),
    )


def send_confirmation(purpose: str) -> rx.Component:
    """Name the address that waits for its confirmation and mail the link again."""
    state = AccountEmailState
    return rx.fragment(
        rx.el.p(
            purpose,
            rx.cond(state.link_sent, "Open the link in the mail to ", "We send a link to "),
            rx.el.b(state.awaited_address, style={"overflowWrap": "anywhere"}),
            rx.cond(state.link_sent, ", then reload this page.", "."),
            class_name="hub-small hub-muted",
        ),
        rx.el.button(
            rx.cond(
                state.mail_pending, "Sending…", rx.cond(state.link_sent, "Send again", "Send link")
            ),
            type="button",
            class_name="hub-button",
            on_click=state.send_confirmation,
            disabled=state.mail_pending,
            custom_attrs={"data-testid": "send-confirmation"},
        ),
        terminal_note(),
    )


def mail_feedback() -> rx.Component:
    """Announce whether the last mail was sent."""
    state = AccountEmailState
    return rx.fragment(
        message_banner(state.mail_success, tone="success", test_id="mail-success"),
        message_banner(state.mail_error, tone="error", test_id="mail-error"),
    )


__all__ = ["mail_feedback", "mail_missing", "send_confirmation", "terminal_note"]
