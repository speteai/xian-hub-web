"""Confirming the email address of an account and resetting a password by mail."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from functools import partial
from typing import Any

import reflex as rx
from sqlmodel import Session

from contracting_hub.config import get_settings
from contracting_hub.database import session_scope
from contracting_hub.models import EmailTokenPurpose, User
from contracting_hub.services.account_email import (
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
    require_authenticated_user,
)
from contracting_hub.states.auth import AuthState

MAIL_WAIT_SECONDS = 15


class AccountEmailState(AuthState):
    """What the signed-in visitor or the holder of a mailed link sees and does."""

    email_confirmed: bool = False
    awaited_address: str = ""
    link_sent: bool = False
    mail_problem: str = ""
    mail_pending: bool = False
    mail_success: str = ""
    mail_error: str = ""
    change_email_error: str = ""
    change_password_error: str = ""
    link_state: str = "loading"
    link_username: str = ""
    link_email: str = ""
    link_error: str = ""
    new_password_error: str = ""

    @rx.var
    def can_send_mail(self) -> bool:
        """Return whether this hub has a mail account."""
        return not get_settings().mail_problems

    @rx.var
    def prints_mail(self) -> bool:
        """Return whether mails appear in the terminal of a development server."""
        return get_settings().prints_mail

    def load_status(self) -> None:
        """Load what the account still has to confirm. Anonymous visitors have nothing to do."""
        self._clear_mail_feedback()
        self.sync_auth_state()
        # Only administrators read which settings are missing.
        self.mail_problem = "; ".join(get_settings().mail_problems) if self.is_admin else ""
        if self.current_user_id is None:
            return
        with session_scope() as session:
            self._apply_status(session, self._require_user(session))

    async def send_confirmation(self):
        """Mail the confirmation link again."""
        sent = self._request_mail(request_confirmation, nothing_sent="Your address is confirmed.")
        if sent is not None:
            yield
            await self._report_delivery(sent)

    async def change_email(self, form_data: dict[str, Any]):
        """Mail a link to a new address."""
        sent = self._request_mail(
            partial(
                request_email_change,
                email=str(form_data.get("email", "")),
                password=str(form_data.get("password", "")),
            ),
            nothing_sent="Your address stays as it is.",
        )
        if sent is not None:
            yield
            await self._report_delivery(sent)

    def load_forgot_page(self) -> None:
        """Start the form without the answers of an earlier visit."""
        self.sync_auth_state()
        self._clear_mail_feedback()

    def submit_forgot(self, form_data: dict[str, Any]) -> None:
        """Ask for a reset link. The answer is the same for every address."""
        self._clear_mail_feedback()
        try:
            request_password_reset(
                str(form_data.get("email", "")), connection_id=self.router.session.session_id
            )
        except AuthServiceError as error:
            self._apply_mail_error(error)
            return
        self.mail_success = (
            "If an account uses this address, a mail with a link is on its way. "
            "The link works for one hour. Nothing there? Look in the spam folder too."
        )

    def load_confirm_page(self) -> None:
        """Show whose address the link confirms. Only the button uses it."""
        self._load_link(EmailTokenPurpose.CONFIRM)

    def load_reset_page(self) -> None:
        """Check the link before somebody types a password."""
        self._load_link(EmailTokenPurpose.RESET)

    def submit_confirmation(self) -> None:
        """Use the confirmation link in the address of the page."""
        self._use_link(confirm_email)

    def submit_reset(self, form_data: dict[str, Any]) -> None:
        """Use the reset link in the address of the page."""
        self._use_link(reset_password, str(form_data.get("password", "")))

    def _request_mail(self, request, *, nothing_sent: str) -> Future[None] | None:
        self._clear_mail_feedback()
        try:
            with session_scope() as session:
                user = self._require_user(session)
                sent = request(session, user, connection_id=self.router.session.session_id)
                self._apply_status(session, user)
        except AuthServiceError as error:
            self._apply_mail_error(error)
            return None
        if sent is None:
            self.mail_success = nothing_sent
        else:
            self.mail_pending = True
        return sent

    async def _report_delivery(self, sent: Future[None]) -> None:
        arrived = await _arrived(sent)
        self.mail_pending = False
        if arrived:
            self.mail_success = f"Sent to {self.awaited_address}. The link works for 24 hours."
        else:
            self.mail_error = "The mail could not be sent. Try again in a few minutes."

    def _require_user(self, session: Session) -> User:
        return require_authenticated_user(session=session, session_token=self.auth_session_token)

    def _apply_status(self, session: Session, user: User) -> None:
        status = load_email_status(session, user)
        self.email_confirmed = status.confirmed
        self.awaited_address = status.awaited_address or ""
        self.link_sent = status.link_sent

    def _load_link(self, purpose: EmailTokenPurpose) -> None:
        self.sync_auth_state()
        self.link_error = ""
        self.new_password_error = ""
        with session_scope() as session:
            link = find_open_link(session, self.router.url.fragment, purpose)
        self.link_state = "invalid" if link is None else "open"
        self.link_username = "" if link is None else link.username
        self.link_email = "" if link is None else link.email

    def _use_link(self, use, *arguments: str) -> None:
        self.link_error = ""
        self.new_password_error = ""
        try:
            with session_scope() as session:
                use(
                    session,
                    self.router.url.fragment,
                    *arguments,
                    connection_id=self.router.session.session_id,
                )
        except AuthServiceError as error:
            if error.code is AuthServiceErrorCode.INVALID_LINK:
                self.link_state = "invalid"
            elif error.field == "password":
                self.new_password_error = str(error)
            else:
                self.link_error = str(error)
            return
        self.link_state = "done"
        self.sync_auth_state()  # A new password ended the session of this browser as well.

    def _apply_mail_error(self, error: AuthServiceError) -> None:
        if error.field == "email":
            self.change_email_error = str(error)
        elif error.field == "password":
            self.change_password_error = str(error)
        else:
            self.mail_error = str(error)

    def _clear_mail_feedback(self) -> None:
        self.mail_pending = False
        self.mail_success = ""
        self.mail_error = ""
        self.change_email_error = ""
        self.change_password_error = ""


async def _arrived(sent: Future[None]) -> bool:
    """Wait for the mail server without holding up other visitors."""
    try:
        await asyncio.wait_for(asyncio.wrap_future(sent), MAIL_WAIT_SECONDS)
    except Exception:
        return False
    return True


__all__ = ["AccountEmailState"]
