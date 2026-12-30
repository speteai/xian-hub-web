"""Pages about an account: signing in, its address and password, and its public profile."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from functools import partial

from fastapi import APIRouter, Request
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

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
    login_user,
    logout_user,
    register_user,
    require_authenticated_user,
)
from contracting_hub.services.profile_settings import load_private_profile_settings_snapshot
from contracting_hub.services.profiles import ProfileServiceError, update_profile
from contracting_hub.utils.meta import (
    ADMIN_CONTRACTS_ROUTE,
    CONFIRM_EMAIL_ROUTE,
    FORGOT_PASSWORD_ROUTE,
    HOME_ROUTE,
    LOGIN_ROUTE,
    PROFILE_SETTINGS_ROUTE,
    REGISTER_ROUTE,
    RESET_PASSWORD_ROUTE,
)
from contracting_hub.web.render import page
from contracting_hub.web.session import (
    SESSION_COOKIE,
    AnonymousOnly,
    ConnectionId,
    Form,
    SignedIn,
    blank_filled,
    count_visitor,
    redirect,
    safe_next,
    sign_in,
)

router = APIRouter()

MAIL_WAIT_SECONDS = 15
REJECTED = 422
LOGIN_PAGE = ("login.html", "Log in")
REGISTER_PAGE = ("register.html", "Create account")
PROFILE_FIELDS = (
    "username",
    "display_name",
    "bio",
    "website_url",
    "github_url",
    "xian_profile_url",
)
RESET_ANSWER = (
    "If an account uses this address, a mail with a link is on its way. "
    "The link works for one hour. Nothing there? Look in the spam folder too."
)


def field_errors(error: Exception, *fields: str) -> dict[str, str]:
    """Put an error next to the field it is about, or above the form."""
    field = getattr(error, "field", None)
    return {field if field in fields else "form": str(error)}


def _counted_page(request: Request, template: str, **context: object) -> Response:
    """Render a form whose use counts towards the limits of this browser."""
    for texts in {"form", "errors", "mail_errors"} & context.keys():
        context[texts] = blank_filled(context[texts])
    response = page(request, template, section="account", **context)
    count_visitor(request, response)
    return response


def _entry_page(
    request: Request, page_of: tuple[str, str], next_path: str | None, **context: object
) -> Response:
    """Show the way into the site; either form remembers where the visitor was going."""
    template, title = page_of
    context = {"form": {}, "errors": {}, **context}
    return _counted_page(request, template, title=title, next_path=safe_next(next_path), **context)


@router.get(LOGIN_ROUTE, dependencies=[AnonymousOnly])
def login_form(request: Request, next: str | None = None) -> Response:
    return _entry_page(request, LOGIN_PAGE, next)


@router.post(LOGIN_ROUTE)
def login(request: Request, form: Form, connection_id: ConnectionId) -> Response:
    """Check the credentials and lead back to where the visitor was."""
    next_path = form.get("next")
    try:
        with session_scope() as session:
            signed_in = login_user(
                session=session,
                email=form.get("email", ""),
                password=form.get("password", ""),
                connection_id=connection_id,
            )
    except AuthServiceError as error:
        errors = field_errors(error, "email", "password")
        return _entry_page(
            request, LOGIN_PAGE, next_path, form=form, errors=errors, status_code=REJECTED
        )
    response = redirect(safe_next(next_path))
    sign_in(response, signed_in.session_token)
    return response


@router.get(REGISTER_ROUTE, dependencies=[AnonymousOnly])
def register_form(request: Request, next: str | None = None) -> Response:
    return _entry_page(request, REGISTER_PAGE, next)


@router.post(REGISTER_ROUTE)
def register(request: Request, form: Form, connection_id: ConnectionId) -> Response:
    """Create an account, sign it in and mail the link that confirms its address."""
    next_path = form.get("next")
    email, password = form.get("email", ""), form.get("password", "")
    try:
        with session_scope() as session:
            user = register_user(
                session=session,
                email=email,
                username=form.get("username", ""),
                password=password,
                display_name=form.get("display_name", "").strip() or None,
                connection_id=connection_id,
            )
            signed_in = login_user(session=session, email=email, password=password)
            mailed = _request_first_confirmation(session, user)
    except AuthServiceError as error:
        errors = field_errors(error, "email", "username", "password")
        return _entry_page(
            request, REGISTER_PAGE, next_path, form=form, errors=errors, status_code=REJECTED
        )
    news = {"toast": "Check your mail to confirm your address."} if mailed else {}
    response = redirect(safe_next(next_path), **news)
    sign_in(response, signed_in.session_token)
    return response


def _request_first_confirmation(session: Session, user: User) -> bool:
    """An account without this mail is complete; its owner can ask for the mail later."""
    try:
        request_confirmation(session, user)
    except AuthServiceError:
        return False
    return True


@router.post("/logout")
def logout(request: Request, form: Form) -> Response:
    """End the session. Pages that need one are left for the start page."""
    with session_scope() as session:
        logout_user(session=session, session_token=request.cookies.get(SESSION_COOKIE))
    path = safe_next(form.get("next"))
    private = path.startswith((PROFILE_SETTINGS_ROUTE, ADMIN_CONTRACTS_ROUTE.rsplit("/", 1)[0]))
    response = redirect(HOME_ROUTE if private else path)
    response.delete_cookie(SESSION_COOKIE)
    return response


def _forgot_page(request: Request, **context: object) -> Response:
    context = {"form": {}, "errors": {}, "sent": "", **context}
    return _counted_page(request, "forgot_password.html", title="Forgot your password?", **context)


@router.get(FORGOT_PASSWORD_ROUTE)
def forgot_form(request: Request) -> Response:
    return _forgot_page(request)


@router.post(FORGOT_PASSWORD_ROUTE)
def forgot(request: Request, form: Form, connection_id: ConnectionId) -> Response:
    """Mail a reset link. The answer is the same for every address."""
    try:
        request_password_reset(form.get("email", ""), connection_id=connection_id)
    except AuthServiceError as error:
        errors = field_errors(error, "email")
        return _forgot_page(request, form=form, errors=errors, status_code=REJECTED)
    return _forgot_page(request, form=form, sent=RESET_ANSWER)


def _link_page(
    request: Request, purpose: EmailTokenPurpose, state: str, **context: object
) -> Response:
    confirms = purpose is EmailTokenPurpose.CONFIRM
    return _counted_page(
        request,
        "confirm_email.html" if confirms else "reset_password.html",
        title="Confirm your address" if confirms else "Choose a new password",
        state=state,
        **{"errors": {}, "token": "", "link": None, **context},
    )


def _open_link(
    request: Request, token: str, purpose: EmailTokenPurpose, **context: object
) -> Response:
    """Show whose link this is. Only the button uses it: mail scanners open links too."""
    with session_scope() as session:
        link = find_open_link(session, token, purpose)
    state = "invalid" if link is None else "open"
    return _link_page(request, purpose, state, token=token, link=link, **context)


def _use_link(
    request: Request, form: Form, purpose: EmailTokenPurpose, use: Callable[[Session, str], None]
) -> Response:
    token = form.get("token", "")
    if form.get("step") == "check":
        return _open_link(request, token, purpose)
    try:
        with session_scope() as session:
            use(session, token)
    except AuthServiceError as error:
        if error.code is AuthServiceErrorCode.INVALID_LINK:
            return _link_page(request, purpose, "invalid")
        errors = field_errors(error, "password")
        return _open_link(request, token, purpose, errors=errors, status_code=REJECTED)
    return _link_page(request, purpose, "done")


@router.get(CONFIRM_EMAIL_ROUTE)
def confirm_form(request: Request) -> Response:
    return _link_page(request, EmailTokenPurpose.CONFIRM, "waiting")


@router.post(CONFIRM_EMAIL_ROUTE)
def confirm(request: Request, form: Form, connection_id: ConnectionId) -> Response:
    use = partial(confirm_email, connection_id=connection_id)
    return _use_link(request, form, EmailTokenPurpose.CONFIRM, use)


@router.get(RESET_PASSWORD_ROUTE)
def reset_form(request: Request) -> Response:
    return _link_page(request, EmailTokenPurpose.RESET, "waiting")


@router.post(RESET_PASSWORD_ROUTE)
def reset(request: Request, form: Form, connection_id: ConnectionId) -> Response:
    use = partial(reset_password, password=form.get("password", ""), connection_id=connection_id)
    return _use_link(request, form, EmailTokenPurpose.RESET, use)


def _settings_page(request: Request, viewer: SignedIn, **context: object) -> Response:
    with session_scope() as session:
        saved = load_private_profile_settings_snapshot(session=session, user_id=viewer.user.id)
        email = load_email_status(session, viewer.user)
    profile = {field: getattr(saved, field) or "" for field in PROFILE_FIELDS}
    context = {"profile": profile, "errors": {}, "mail_errors": {}, "new_email": "", **context}
    return _counted_page(
        request, "profile_settings.html", title="Profile settings", email=email, **context
    )


@router.get(PROFILE_SETTINGS_ROUTE)
def settings_form(request: Request, viewer: SignedIn) -> Response:
    return _settings_page(request, viewer)


@router.post(PROFILE_SETTINGS_ROUTE)
def save_profile(request: Request, form: Form, viewer: SignedIn) -> Response:
    """Save what others see of this account."""
    profile = {field: form.get(field, "") for field in PROFILE_FIELDS}
    optional = {field: value.strip() or None for field, value in profile.items()}
    try:
        with session_scope() as session:
            update_profile(
                session=session,
                user_id=viewer.user.id,
                **{**optional, "username": profile["username"]},
            )
    except ProfileServiceError as error:
        errors = field_errors(error, *PROFILE_FIELDS)
        return _settings_page(request, viewer, profile=profile, errors=errors, status_code=REJECTED)
    return redirect(PROFILE_SETTINGS_ROUTE, profile="Profile updated.")


type MailRequest = Callable[[Session, User], Future[None] | None]


def _request_mail(viewer: SignedIn, request_mail: MailRequest) -> tuple[Future[None] | None, str]:
    """Return the mail on its way, if one is needed, and the address it goes to."""
    with session_scope() as session:
        user = require_authenticated_user(session=session, session_token=viewer.session_token)
        sent = request_mail(session, user)
        return sent, load_email_status(session, user).awaited_address or ""


async def _delivery(sent: Future[None] | None, address: str, nothing_sent: str) -> dict[str, str]:
    """Say whether the mail server took the mail, without holding up other visitors."""
    if sent is None:
        return {"mail": nothing_sent}
    try:
        await asyncio.wait_for(asyncio.wrap_future(sent), MAIL_WAIT_SECONDS)
    except Exception:
        return {"mail_error": "The mail could not be sent. Try again in a few minutes."}
    return {"mail": f"Sent to {address}. The link works for 24 hours."}


@router.post("/account/confirmation-mail")
async def send_confirmation(form: Form, viewer: SignedIn, connection_id: ConnectionId) -> Response:
    """Mail the confirmation link again."""
    request_mail = partial(request_confirmation, connection_id=connection_id)
    try:
        sent, address = await run_in_threadpool(_request_mail, viewer, request_mail)
    except AuthServiceError as error:
        return redirect(safe_next(form.get("next")), mail_error=str(error))
    news = await _delivery(sent, address, "Your address is confirmed.")
    return redirect(safe_next(form.get("next")), **news)


@router.post(f"{PROFILE_SETTINGS_ROUTE}/email")
async def change_email(
    request: Request, form: Form, viewer: SignedIn, connection_id: ConnectionId
) -> Response:
    """Mail a link to a new address. The old one stays until the link is used."""
    request_mail = partial(
        request_email_change,
        email=form.get("email", ""),
        password=form.get("password", ""),
        connection_id=connection_id,
    )
    try:
        sent, address = await run_in_threadpool(_request_mail, viewer, request_mail)
    except AuthServiceError as error:
        return await run_in_threadpool(
            _settings_page,
            request,
            viewer,
            mail_errors=field_errors(error, "email", "password"),
            new_email=form.get("email", ""),
            status_code=REJECTED,
        )
    news = await _delivery(sent, address, "Your address stays as it is.")
    return redirect(PROFILE_SETTINGS_ROUTE, **news)


@router.get(f"{PROFILE_SETTINGS_ROUTE}/email")
def settings_after_reload() -> Response:
    """A rejected address change leaves the browser here; asking again shows the settings."""
    return redirect(PROFILE_SETTINGS_ROUTE)
