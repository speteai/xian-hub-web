"""Turn templates into pages."""

from __future__ import annotations

from functools import cache
from hashlib import sha256
from pathlib import Path

from fastapi import Request
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from starlette.responses import HTMLResponse
from starlette.staticfiles import StaticFiles

from contracting_hub.config import get_settings
from contracting_hub.utils import meta
from contracting_hub.web.code import highlighted
from contracting_hub.web.labels import FILTERS, finding_place, lint_summary, rating
from contracting_hub.web.session import find_viewer, finish_cookies, login_path, read_flash

STATIC_DIR = Path(__file__).parent / "static"
STATIC_ROUTE = "/static"
CONTENT_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class Assets(StaticFiles):
    """Static files. An address with a version never changes its content."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        lifetime = "31536000, immutable" if scope["query_string"] else "86400"
        response.headers["Cache-Control"] = f"public, max-age={lifetime}"
        return response


@cache
def asset(name: str) -> str:
    """Return the address of a static file, which changes together with its content."""
    digest = sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:12]
    return f"{STATIC_ROUTE}/{name}?v={digest}"


TEMPLATES = Environment(
    loader=PackageLoader("contracting_hub.web"),
    autoescape=select_autoescape(),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
TEMPLATES.globals |= {name: getattr(meta, name) for name in meta.__all__}
TEMPLATES.globals |= {
    "asset": asset,
    "finding_place": finding_place,
    "highlighted": highlighted,
    "login_path": login_path,
    "lint_summary": lint_summary,
    "rating": rating,
}
TEMPLATES.filters |= FILTERS
TEMPLATES.globals["icon"] = TEMPLATES.get_template("icons.html").module.icon
for name, file in {
    "ui": "parts.html",
    "catalog": "catalog.html",
    "account": "account.html",
    "admin": "admin_parts.html",
}.items():
    TEMPLATES.globals[name] = TEMPLATES.get_template(file).module


def message(
    request: Request,
    heading: str,
    body: str,
    action: tuple[str, str],
    *,
    status_code: int,
    section: str | None = None,
) -> HTMLResponse:
    """Say why there is no page here and offer a way on."""
    label, href = action
    return page(
        request,
        "message.html",
        title=heading,
        status_code=status_code,
        section=section,
        heading=heading,
        body=body,
        action_label=label,
        action_href=href,
    )


def page(
    request: Request, template: str, *, title: str = "", status_code: int = 200, **context: object
) -> HTMLResponse:
    """Render a template for the visitor behind a request."""
    content = TEMPLATES.get_template(template).render(
        title=f"{title} | {meta.APP_NAME}" if title else meta.APP_NAME,
        viewer=find_viewer(request),
        flash=read_flash(request),
        path=request.url.path,
        settings=get_settings(),
        **{"section": None, **context},
    )
    response = HTMLResponse(content, status_code=status_code)
    response.headers["Content-Security-Policy"] = CONTENT_POLICY
    response.headers["Cache-Control"] = "private, no-cache"
    finish_cookies(request, response)
    return response
