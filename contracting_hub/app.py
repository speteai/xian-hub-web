"""The web application: the site, its static files and the catalog API on one port."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.responses import Response

from contracting_hub.api import api
from contracting_hub.services.mail import report_mail_setup
from contracting_hub.sitemap import SITEMAP_ROUTE, sitemap
from contracting_hub.utils.meta import HOME_ROUTE
from contracting_hub.web import account, admin, public
from contracting_hub.web.render import STATIC_DIR, STATIC_ROUTE, Assets, message
from contracting_hub.web.session import RedirectNeeded, find_viewer, protect, redirect

HOME = ("Go to the start page", HOME_ROUTE)


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    report_mail_setup()
    yield


app = FastAPI(lifespan=_lifespan, openapi_url=None)
app.middleware("http")(protect)
app.mount("/api/v1", api)
app.add_route(SITEMAP_ROUTE, sitemap)
app.mount(STATIC_ROUTE, Assets(directory=STATIC_DIR))
for area in (public, account, admin):
    for route in area.router.routes:
        if "GET" in route.methods:
            route.methods.add("HEAD")  # Link previews and uptime checks ask without a body.
    app.include_router(area.router)


@app.exception_handler(RedirectNeeded)
def _lead_on(request: Request, needed: RedirectNeeded) -> Response:
    # Whoever pressed a button had a page that only signed-in visitors get.
    acted = request.method == "POST" and find_viewer(request) is None
    news = {"toast": "Your session has ended. Log in again."} if acted else {}
    return redirect(needed.path, **news)


@app.exception_handler(HTTPException)
def _no_page(request: Request, error: HTTPException) -> Response:
    heading = "Page not found" if error.status_code == 404 else "This did not work"
    body = "The address may be wrong, or the page has moved."
    return message(request, heading, body, HOME, status_code=error.status_code)


@app.exception_handler(SQLAlchemyError)
def _no_database(request: Request, _: SQLAlchemyError) -> Response:
    request.state.viewer = None  # Looking for the account would fail the same way.
    return message(
        request,
        "This page could not be loaded",
        "The catalog does not answer. Reload the page to try again.",
        HOME,
        status_code=503,
    )
