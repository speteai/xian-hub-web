"""Confirm an email address and reset a password through a link in a mail."""

from __future__ import annotations

import secrets
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, delete, or_, select

from contracting_hub.config import AppSettings, get_settings
from contracting_hub.database import session_scope
from contracting_hub.models import (
    AuthSession,
    EmailToken,
    EmailTokenPurpose,
    User,
    UserStatus,
    utc_now,
)
from contracting_hub.repositories import AuthRepository
from contracting_hub.services.auth import (
    SESSION_TOKEN_BYTES,
    AuthServiceError,
    AuthServiceErrorCode,
    build_session_token_hash,
    check_password,
    clear_failed_logins,
    hash_password,
    normalize_email,
    normalize_new_email,
    reserve_attempt,
    reserve_connection_attempt,
    validate_new_password,
)
from contracting_hub.services.mail import OUTBOX, Letter, send_letter
from contracting_hub.utils.dates import coerce_utc_datetime
from contracting_hub.utils.email_address import is_mailbox
from contracting_hub.utils.meta import CONFIRM_EMAIL_ROUTE, RESET_PASSWORD_ROUTE

LINK_LIFETIMES = {
    EmailTokenPurpose.CONFIRM: timedelta(days=1),
    EmailTokenPurpose.RESET: timedelta(hours=1),
}
# Of each purpose, to one account and to one address, within the window of the sign-in limits.
MAX_MAILS = 3


@dataclass(frozen=True)
class EmailStatus:
    """What an account still has to do about its address."""

    confirmed: bool
    awaited_address: str | None
    link_sent: bool


@dataclass(frozen=True)
class OpenLink:
    """The account and address a link that still works belongs to."""

    username: str
    email: str


def load_email_status(session: Session, user: User, *, now: datetime | None = None) -> EmailStatus:
    """Return whether the address is confirmed and which one still has to be."""
    token = session.exec(
        select(EmailToken).where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == EmailTokenPurpose.CONFIRM,
            EmailToken.expires_at > (now or utc_now()),
        )
    ).first()
    confirmed = user.email_confirmed_at is not None
    fallback = None if confirmed else user.email
    return EmailStatus(
        confirmed=confirmed,
        awaited_address=fallback if token is None else token.email,
        link_sent=token is not None,
    )


def request_confirmation(
    session: Session, user: User, *, connection_id: str | None = None, now: datetime | None = None
) -> Future[None] | None:
    """Mail a link to the address that waits for its confirmation, if there is one."""
    requested_at = now or utc_now()
    reserve_connection_attempt(connection_id, now=requested_at)
    address = load_email_status(session, user, now=requested_at).awaited_address
    if address is None:
        return None
    if not is_mailbox(address):  # accepted by an earlier version
        raise AuthServiceError(
            AuthServiceErrorCode.INVALID_EMAIL,
            "Your address can't get mail. Enter another one in your profile settings.",
            field="form",
        )
    return _mail_confirmation(session, user, address, now=requested_at)


def request_email_change(
    session: Session,
    user: User,
    *,
    email: str,
    password: str,
    connection_id: str | None = None,
    now: datetime | None = None,
) -> Future[None] | None:
    """Mail a link to a new address. The account keeps the old one until the link is used.

    Entering the confirmed address of the account drops an open change instead.
    """
    requested_at = now or utc_now()
    reserve_connection_attempt(connection_id, now=requested_at)
    address = normalize_new_email(email)
    if not check_password(user, password, now=requested_at):
        raise AuthServiceError(
            AuthServiceErrorCode.INVALID_CREDENTIALS,
            "This is not your current password.",
            field="password",
        )
    if address == user.email and user.email_confirmed_at is not None:
        _delete_tokens(session, user, EmailToken.purpose == EmailTokenPurpose.CONFIRM)
        session.commit()
        return None
    if address != user.email and AuthRepository(session).get_user_by_email(address) is not None:
        raise _address_taken()
    return _mail_confirmation(session, user, address, now=requested_at)


def request_password_reset(
    email: str, *, connection_id: str | None = None, now: datetime | None = None
) -> Future[None]:
    """Mail a link for a new password to the account of this address, if there is one.

    The account is looked up after the answer, so neither the answer nor its time tells.
    """
    requested_at = now or utc_now()
    settings = _mailing_settings()
    address = normalize_email(email)
    reserve_connection_attempt(connection_id, now=requested_at)
    return OUTBOX.submit(lambda: _mail_password_reset(address, settings, now=requested_at))


def find_open_link(
    session: Session, token: str, purpose: EmailTokenPurpose, *, now: datetime | None = None
) -> OpenLink | None:
    """Look at a link without using it."""
    row = _find_token(session, token, purpose, now=now or utc_now())
    if row is None:
        return None
    return OpenLink(username=_username(row.user), email=row.email)


def confirm_email(
    session: Session, token: str, *, connection_id: str | None = None, now: datetime | None = None
) -> None:
    """Make the address a link was mailed to the confirmed address of its account."""
    used_at = now or utc_now()
    reserve_connection_attempt(connection_id, now=used_at)
    try:
        user = _use_token(session, token, EmailTokenPurpose.CONFIRM, now=used_at)
        # Links for a new password still work, unless they went to the previous address.
        _delete_tokens(
            session,
            user,
            or_(
                EmailToken.purpose == EmailTokenPurpose.CONFIRM,
                EmailToken.email != user.email,
            ),
        )
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise _address_taken() from error


def reset_password(
    session: Session,
    token: str,
    password: str,
    *,
    connection_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """Set a new password, end every session of the account and void its other links."""
    used_at = now or utc_now()
    reserve_connection_attempt(connection_id, now=used_at)
    validate_new_password(password)
    user = _use_token(session, token, EmailTokenPurpose.RESET, now=used_at)
    user.password_hash = hash_password(password)
    session.exec(delete(AuthSession).where(AuthSession.user_id == user.id))
    _delete_tokens(session, user)
    session.commit()
    clear_failed_logins(user)


def _mailing_settings() -> AppSettings:
    settings = get_settings()
    if settings.mail_problems:
        raise AuthServiceError(
            AuthServiceErrorCode.MAIL_UNAVAILABLE,
            "This hub can't send mail yet.",
            field="form",
        )
    return settings


def _mail_confirmation(
    session: Session, user: User, address: str, *, now: datetime
) -> Future[None]:
    settings = _mailing_settings()
    _reserve_mail(user, EmailTokenPurpose.CONFIRM, address, now=now)
    # Only the address that was entered last may still be confirmed.
    _delete_tokens(
        session,
        user,
        EmailToken.purpose == EmailTokenPurpose.CONFIRM,
        EmailToken.email != address,
    )
    token = _add_token(session, user, EmailTokenPurpose.CONFIRM, address, now=now)
    letter = Letter(
        recipient=address,
        subject="Confirm your email address",
        body=f"""Hello @{_username(user)},

please confirm that this email address belongs to your Xian Hub account:

{settings.public_url}{CONFIRM_EMAIL_ROUTE}#{token}

The link works once, within 24 hours. After that you can star and rate contracts.

You get this mail because this address was entered at {settings.public_url}.
If that was not you, just ignore it. Without the link nothing happens.
""",
    )
    session.commit()
    return OUTBOX.submit(lambda: send_letter(letter, settings))


def _mail_password_reset(address: str, settings: AppSettings, *, now: datetime) -> None:
    with session_scope() as session:
        user = AuthRepository(session).get_user_by_email(address)
        if user is None or user.status is not UserStatus.ACTIVE:
            return
        try:
            _reserve_mail(user, EmailTokenPurpose.RESET, address, now=now)
        except AuthServiceError:
            return  # Telling would give the account away. The mails before still work.
        token = _add_token(session, user, EmailTokenPurpose.RESET, address, now=now)
        letter = Letter(
            recipient=address,
            subject="Choose a new password",
            body=f"""Hello @{_username(user)},

somebody asked for a new password for your Xian Hub account. You can choose it here:

{settings.public_url}{RESET_PASSWORD_ROUTE}#{token}

The link works once, within one hour. The new password signs you out everywhere.

You get this mail because this address belongs to an account at {settings.public_url}.
If you did not ask for it, just ignore it. Your password stays as it is.
""",
        )
        session.commit()
    send_letter(letter, settings)


def _reserve_mail(user: User, purpose: EmailTokenPurpose, address: str, *, now: datetime) -> None:
    reserve_attempt((f"{purpose.value} mail of account", user.id), limit=MAX_MAILS, now=now)
    reserve_attempt((f"{purpose.value} mail to", address), limit=MAX_MAILS, now=now)


def _add_token(
    session: Session, user: User, purpose: EmailTokenPurpose, address: str, *, now: datetime
) -> str:
    """Store only the hash; the token itself exists in the mail alone."""
    session.exec(delete(EmailToken).where(EmailToken.expires_at <= now))
    token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    session.add(
        EmailToken(
            user_id=user.id,
            purpose=purpose,
            email=address,
            token_hash=build_session_token_hash(token),
            expires_at=now + LINK_LIFETIMES[purpose],
        )
    )
    return token


def _find_token(
    session: Session, token: str, purpose: EmailTokenPurpose, *, now: datetime
) -> EmailToken | None:
    row = session.exec(
        select(EmailToken).where(
            EmailToken.token_hash == build_session_token_hash(token),
            EmailToken.purpose == purpose,
        )
    ).first()
    if row is None or coerce_utc_datetime(row.expires_at) <= now:
        return None
    return row if row.user.status is UserStatus.ACTIVE else None


def _use_token(session: Session, token: str, purpose: EmailTokenPurpose, *, now: datetime) -> User:
    """Spend a link. It proves that the account owns the address it was mailed to."""
    row = _find_token(session, token, purpose, now=now)
    if row is not None:
        user, address = row.user, row.email
        spent = session.exec(delete(EmailToken).where(EmailToken.id == row.id)).rowcount
        if spent == 1:  # Another process can be faster.
            user.email = address
            user.email_confirmed_at = now
            session.flush()
            return user
    raise AuthServiceError(
        AuthServiceErrorCode.INVALID_LINK, "This link doesn't work any more.", field="form"
    )


def _delete_tokens(session: Session, user: User, *conditions: object) -> None:
    session.exec(delete(EmailToken).where(EmailToken.user_id == user.id, *conditions))


def _username(user: User) -> str:
    return user.profile.username if user.profile is not None else user.email.partition("@")[0]


def _address_taken() -> AuthServiceError:
    return AuthServiceError(
        AuthServiceErrorCode.DUPLICATE_EMAIL,
        "An account with this email already exists.",
        field="email",
    )


__all__ = [
    "EmailStatus",
    "LINK_LIFETIMES",
    "MAX_MAILS",
    "OpenLink",
    "confirm_email",
    "find_open_link",
    "load_email_status",
    "request_confirmation",
    "request_email_change",
    "request_password_reset",
    "reset_password",
]
