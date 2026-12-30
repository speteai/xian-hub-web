"""Who is visiting, and the cookies and rules that keep it that way."""

from __future__ import annotations

import json
import secrets
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote, unquote, urlencode, urlsplit

from fastapi import Depends, Request
from starlette.datastructures import ImmutableMultiDict
from starlette.responses import PlainTextResponse, RedirectResponse, Response

from contracting_hub.config import get_settings
from contracting_hub.database import session_scope
from contracting_hub.models import User, UserRole
from contracting_hub.services.auth import (
    DEFAULT_AUTH_SESSION_TTL,
    RouteGuardMode,
    evaluate_route_guard,
    resolve_current_user,
)
from contracting_hub.utils.meta import HOME_ROUTE, LOGIN_ROUTE, REGISTER_ROUTE

SESSION_COOKIE = "contracting_hub_session"
FLASH_COOKIE = "contracting_hub_flash"
VISITOR_COOKIE = "contracting_hub_visitor"
FLASH_SECONDS = 60
READING_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Viewer:
    """The signed-in account behind a request."""

    user: User
    session_token: str

    @property
    def is_admin(self) -> bool:
        return self.user.role is UserRole.ADMIN

    @property
    def username(self) -> str:
        return self.user.profile.username if self.user.profile else ""

    @property
    def label(self) -> str:
        """The name others know this account by."""
        display_name = self.user.profile.display_name if self.user.profile else None
        return display_name or (f"@{self.username}" if self.username else self.user.email)

    @property
    def secondary(self) -> str:
        """A second line that tells accounts with the same name apart."""
        if self.username and self.label != f"@{self.username}":
            return f"@{self.username}"
        return self.user.email if self.label != self.user.email else ""


class RedirectNeeded(Exception):
    """This visitor belongs on another page."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


def find_viewer(request: Request) -> Viewer | None:
    """Resolve the session cookie once per request."""
    if not hasattr(request.state, "viewer"):
        token = request.cookies.get(SESSION_COOKIE, "")
        with session_scope() as session:
            user = resolve_current_user(session=session, session_token=token)
        request.state.viewer = Viewer(user, token) if user is not None else None
        request.state.session_ended = bool(token) and user is None
    return request.state.viewer


def _guard(request: Request, mode: RouteGuardMode) -> Viewer | None:
    viewer = find_viewer(request)
    decision = evaluate_route_guard(
        mode=mode,
        user=viewer.user if viewer else None,
        login_route=LOGIN_ROUTE,
        home_route=HOME_ROUTE,
    )
    if decision.redirect_to is None:
        return viewer
    path = decision.redirect_to
    if decision.remember_requested_path:
        path = login_path(_page_of(request))
    raise RedirectNeeded(path)


def _page_of(request: Request) -> str:
    """The page a request belongs to; an action is not a page to come back to."""
    if request.method in READING_METHODS:
        return request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return urlsplit(request.headers.get("referer", "")).path or HOME_ROUTE


def _signed_in(request: Request) -> Viewer | None:
    return _guard(request, RouteGuardMode.AUTHENTICATED)


def _admin(request: Request) -> Viewer | None:
    return _guard(request, RouteGuardMode.ADMIN)


def _anonymous(request: Request) -> None:
    _guard(request, RouteGuardMode.ANONYMOUS_ONLY)


async def _read_form(request: Request) -> ImmutableMultiDict[str, str]:
    """Read a form with the line breaks people typed; browsers send every one as CRLF."""
    form = await request.form()
    return ImmutableMultiDict(
        [(name, str(value).replace("\r\n", "\n")) for name, value in form.multi_items()]
    )


def _connection_id(request: Request) -> str:
    """Tell visitors behind one address apart. Without the cookie all of them share a count."""
    address = request.client.host if request.client else ""
    return request.cookies.get(VISITOR_COOKIE) or f"address:{address}"


SignedIn = Annotated[Viewer, Depends(_signed_in)]
Admin = Annotated[Viewer, Depends(_admin)]
AnonymousOnly = Depends(_anonymous)
Form = Annotated[ImmutableMultiDict[str, str], Depends(_read_form)]
ConnectionId = Annotated[str, Depends(_connection_id)]


def safe_next(path: str | None) -> str:
    """Return the page to open after signing in. Only pages of this site are accepted."""
    candidate = (path or "").strip()
    elsewhere = not candidate.startswith("/") or candidate.startswith(("//", "/\\"))
    if elsewhere or urlsplit(candidate).path in {LOGIN_ROUTE, REGISTER_ROUTE}:
        return HOME_ROUTE
    return candidate


def login_path(next_path: str, route: str = LOGIN_ROUTE) -> str:
    """Build the address of a sign-in page that leads back to where the visitor was."""
    target = safe_next(next_path)
    return route if target == HOME_ROUTE else f"{route}?{urlencode({'next': target})}"


def blank_filled(texts: Mapping[str, str]) -> defaultdict[str, str]:
    """Let a template ask for any text; one that is not there is empty."""
    return defaultdict(str, texts)


def redirect(path: str, **flash: str) -> RedirectResponse:
    """Lead on after an action, with messages that the next page shows once."""
    response = RedirectResponse(path, status_code=303)
    if flash:
        set_cookie(response, FLASH_COOKIE, quote(json.dumps(flash)), max_age=FLASH_SECONDS)
    return response


def read_flash(request: Request) -> defaultdict[str, str]:
    """Return the messages the previous action left."""
    try:
        flash = json.loads(unquote(request.cookies.get(FLASH_COOKIE, "{}")))
    except ValueError:
        flash = {}
    return blank_filled(flash if isinstance(flash, dict) else {})


def sign_in(response: Response, session_token: str) -> None:
    """Keep the visitor signed in as long as the session lives."""
    seconds = int(DEFAULT_AUTH_SESSION_TTL.total_seconds())
    set_cookie(response, SESSION_COOKIE, session_token, max_age=seconds)


def finish_cookies(request: Request, response: Response) -> None:
    """Drop shown messages and the cookie of a session that has ended."""
    if FLASH_COOKIE in request.cookies:
        response.delete_cookie(FLASH_COOKIE)
    if getattr(request.state, "session_ended", False):
        response.delete_cookie(SESSION_COOKIE)


def count_visitor(request: Request, response: Response) -> None:
    """Mark this browser, so that its failed sign-ins do not count against its neighbours."""
    if VISITOR_COOKIE not in request.cookies:
        set_cookie(response, VISITOR_COOKIE, secrets.token_urlsafe(16))


def set_cookie(response: Response, name: str, value: str, *, max_age: int | None = None) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=get_settings().environment == "production",
    )


def _comes_from_this_site(request: Request) -> bool:
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in {"same-origin", "none"}
    origin = request.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == request.headers.get("host")


async def protect(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Refuse actions that another site started, and tell the browser what pages may do."""
    if request.method not in READING_METHODS and not _comes_from_this_site(request):
        return PlainTextResponse("This request came from another site.", status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response
