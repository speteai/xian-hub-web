"""Authenticated profile settings page."""

from __future__ import annotations

import reflex as rx

from contracting_hub.components import (
    app_shell,
    once_loaded,
    page_error_state,
    page_loading_state,
    page_section,
)
from contracting_hub.components.auth_form import auth_field
from contracting_hub.components.email_confirmation import (
    mail_feedback,
    mail_missing,
    send_confirmation,
)
from contracting_hub.components.primitives import (
    bound_field,
    link_button,
    message_banner,
    text_area,
)
from contracting_hub.states import AccountEmailState, AuthState, ProfileSettingsState
from contracting_hub.utils.meta import PROFILE_SETTINGS_ROUTE

ROUTE = PROFILE_SETTINGS_ROUTE
ON_LOAD = [
    AuthState.guard_authenticated_route,
    ProfileSettingsState.load_page,
    AccountEmailState.load_status,
]


def _profile_field(label: str, name: str, **props: object) -> rx.Component:
    return bound_field(
        ProfileSettingsState, label, name, form="profile", value=f"profile_{name}", **props
    )


def _profile_form() -> rx.Component:
    state = ProfileSettingsState
    return rx.form(
        message_banner(state.profile_success_message, tone="success"),
        message_banner(state.profile_form_error, tone="error"),
        rx.el.div(
            _profile_field(
                "Username",
                "username",
                error=state.profile_username_error,
                helper="Lowercase letters, numbers or underscores.",
                placeholder="alice_validator",
                auto_complete="username",
                required=True,
            ),
            _profile_field(
                "Display name",
                "display_name",
                error=state.profile_display_name_error,
                placeholder="Alice Validator",
                auto_complete="name",
            ),
            class_name="hub-form-grid",
        ),
        _profile_field(
            "Bio",
            "bio",
            error=state.profile_bio_error,
            control=text_area,
            placeholder="Tell developers what you build on Xian.",
            rows="5",
        ),
        rx.el.div(
            _profile_field(
                "Website URL",
                "website_url",
                error=state.profile_website_url_error,
                type="url",
                placeholder="https://example.com",
            ),
            _profile_field(
                "GitHub URL",
                "github_url",
                error=state.profile_github_url_error,
                type="url",
                placeholder="https://github.com/alice",
            ),
            _profile_field(
                "Xian profile URL",
                "xian_profile_url",
                error=state.profile_xian_profile_url_error,
                type="url",
                placeholder="https://xian.org/u/alice",
            ),
            class_name="hub-form-grid",
        ),
        rx.el.div(
            rx.el.button("Save profile", type="submit", class_name="hub-button primary"),
            rx.cond(
                state.current_username,
                link_button("View public profile", "/developers/" + state.current_username.to(str)),
            ),
            class_name="hub-row",
        ),
        on_submit=state.submit_profile,
        class_name="hub-stack",
        style={"--hub-gap": "1.1rem"},
        custom_attrs={"data-testid": "profile-settings-form"},
    )


def _email_form() -> rx.Component:
    state = AccountEmailState
    return rx.form(
        rx.el.div(
            auth_field(
                form="email",
                label="New email",
                name="email",
                input_type="email",
                autocomplete="email",
                error=state.change_email_error,
            ),
            auth_field(
                form="email",
                label="Current password",
                name="password",
                input_type="password",
                autocomplete="current-password",
                error=state.change_password_error,
            ),
            class_name="hub-form-grid",
        ),
        rx.el.div(
            rx.el.button(
                "Change address",
                type="submit",
                class_name="hub-button",
                disabled=state.mail_pending,
            ),
            class_name="hub-row",
        ),
        on_submit=state.change_email,
        class_name="hub-stack",
        style={"--hub-gap": "1.1rem"},
        custom_attrs={"data-testid": "change-email-form"},
    )


def _email_section() -> rx.Component:
    state = AccountEmailState
    return page_section(
        rx.el.div(
            rx.el.h2("Email address", class_name="hub-subtitle"),
            rx.el.p(
                rx.el.b(state.current_user_email, style={"overflowWrap": "anywhere"}),
                rx.cond(state.email_confirmed, " is confirmed.", " is not confirmed yet."),
                " You log in with it, and others never see it.",
            ),
            rx.cond(
                state.can_send_mail,
                rx.fragment(
                    rx.cond(state.awaited_address != "", send_confirmation("")),
                    mail_feedback(),
                    _email_form(),
                ),
                mail_missing("Until then an address can't be confirmed or changed."),
            ),
            class_name="hub-stack",
            style={"--hub-gap": ".9rem", "justifyItems": "start"},
        ),
        custom_attrs={"data-testid": "email-section"},
    )


def index() -> rx.Component:
    """Render the authenticated profile settings page."""
    return app_shell(
        rx.box(
            once_loaded(
                rx.cond(
                    ProfileSettingsState.has_load_error,
                    page_error_state(
                        title="Profile settings could not be loaded",
                        body=ProfileSettingsState.load_error_message,
                        test_id="profile-settings-error",
                        action=link_button("Try again", PROFILE_SETTINGS_ROUTE),
                    ),
                    rx.el.div(
                        page_section(_profile_form()), _email_section(), class_name="hub-stack"
                    ),
                ),
                page_loading_state(
                    title="Loading profile settings",
                    body="Preparing your editable profile details.",
                    test_id="profile-settings-loading",
                ),
            ),
            custom_attrs={"data-testid": "profile-settings-page"},
        ),
        page_title="Profile settings",
        page_intro="This is what others see next to the contracts you publish.",
        section="account",
        auth_state=ProfileSettingsState,
    )


__all__ = ["ON_LOAD", "ROUTE", "index"]
