"""Pages everybody can read: packages, contracts and developers."""

from __future__ import annotations

import re
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from starlette.responses import Response

from contracting_hub.config import get_settings
from contracting_hub.database import session_scope
from contracting_hub.integrations.playground import build_playground_url
from contracting_hub.models import ContractPackageKind
from contracting_hub.services.account_email import load_email_status
from contracting_hub.services.contract_browse import (
    ContractBrowseSnapshot,
    build_contract_browse_path,
    load_public_contract_browse_snapshot_safe,
    normalize_contract_browse_sort,
)
from contracting_hub.services.contract_detail import (
    ContractDetailSnapshot,
    load_contract_detail_engagement_snapshot_safe,
    load_public_contract_detail_snapshot_safe,
)
from contracting_hub.services.developer_leaderboard import (
    load_public_developer_leaderboard_snapshot_safe,
)
from contracting_hub.services.developer_profiles import load_public_developer_profile_snapshot_safe
from contracting_hub.services.homepage import load_public_home_page_snapshot_safe
from contracting_hub.services.package_catalog import catalog, detail
from contracting_hub.services.ratings import ContractRatingServiceError, submit_contract_rating
from contracting_hub.services.stars import ContractStarServiceError, toggle_contract_star
from contracting_hub.utils import build_contract_rating_display
from contracting_hub.utils.meta import (
    BROWSE_ROUTE,
    DEVELOPER_LEADERBOARD_ROUTE,
    HOME_ROUTE,
    build_contract_detail_path,
)
from contracting_hub.web.render import message, page
from contracting_hub.web.session import Form, SignedIn, find_viewer, redirect, safe_next
from contracting_hub.web.shelves import build_home_shelves

router = APIRouter()

PACKAGE_KINDS = [("", "All"), *((kind.value, kind.value.title()) for kind in ContractPackageKind)]
CONTRACT_SORTS = [
    ("relevance", "Best match"),
    ("featured", "Featured"),
    ("newest", "Newest"),
    ("recently_updated", "Recently updated"),
    ("most_starred", "Most starred"),
    ("top_rated", "Top rated"),
    ("alphabetical", "Alphabetical"),
]
ACTIVITY_WINDOWS = [(str(days), f"{days} days") for days in (30, 90, 180, 365)]


@router.get("/")
def home(request: Request, query: str = "", kind: str = "") -> Response:
    """Find a package, or jump to a contract. A search puts its results first."""
    filtered = bool(query or kind)
    with session_scope() as session:
        cards = catalog(session, query, kind)
    return page(
        request,
        "home.html",
        section="packages",
        query=query,
        kind=kind,
        kinds=PACKAGE_KINDS,
        filtered=filtered,
        cards=cards,
        shelves=[] if filtered else build_home_shelves(load_public_home_page_snapshot_safe()),
    )


@router.get("/packages/{slug}")
def package(request: Request, slug: str, version: str | None = None) -> Response:
    """Show one release with its deployment order."""
    with session_scope() as session:
        release = detail(session, slug, version)
    if release is None:
        return message(
            request,
            "Package release not found",
            "It may have been withdrawn, or the version in the address is wrong.",
            ("Show all packages", HOME_ROUTE),
            status_code=404,
            section="packages",
        )
    archive = f"/api/v1/packages/{slug}/releases/{release['version']}/archive"
    return page(
        request,
        "package.html",
        title=release["title"],
        section="packages",
        release={**release, "download_href": archive},
    )


@router.get("/browse")
def browse(
    request: Request,
    query: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    sort: str | None = None,
) -> Response:
    """Search and filter every published contract."""
    results = load_public_contract_browse_snapshot_safe(
        query=query,
        category_slug=category,
        tag=tag,
        sort=sort,
        page=request.query_params.get("page"),
    )
    return page(
        request,
        "browse.html",
        title="Contracts",
        section="contracts",
        results=results,
        categories=[("", "All categories"), *_counted(results.available_categories)],
        tags=[("", "All tags"), *_counted(results.available_tags)],
        sorts=CONTRACT_SORTS,
        idle_sort=normalize_contract_browse_sort(None, has_query=bool(results.query)).value,
        window_label=_window_label(results),
        pages=_page_links(results),
    )


def _counted(options) -> list[tuple[str, str]]:
    return [(option.value, f"{option.label} ({option.count})") for option in options]


def _window_label(results: ContractBrowseSnapshot) -> str:
    if results.total_results == 0:
        return "No contracts match the current browse state."
    first = (results.current_page - 1) * results.page_size + 1
    return f"Showing {first}-{first + len(results.results) - 1} of {results.total_results}"


def _page_links(results: ContractBrowseSnapshot) -> list[tuple[str, str, bool]]:
    """Return label, address and whether it is the open page, for five pages and two arrows."""
    current, last = results.current_page, results.total_pages

    def link(label: str, number: int) -> tuple[str, str, bool]:
        href = build_contract_browse_path(
            query=results.query,
            category_slug=results.category_slug,
            tag=results.tag,
            sort=results.sort,
            page=number,
        )
        return label, href if 1 <= number <= last else "", label == str(current)

    start = max(1, min(current - 2, last - 4))
    numbers = range(start, min(last, start + 4) + 1)
    return [
        link("Previous", current - 1),
        *(link(str(number), number) for number in numbers),
        link("Next", current + 1),
    ]


@router.get("/contracts/{slug}")
def contract(request: Request, slug: str, version: str | None = None) -> Response:
    """Show the source first, and everything about it one tab away."""
    found = load_public_contract_detail_snapshot_safe(slug=slug, semantic_version=version)
    if not found.found:
        return _contract_missing(request)
    viewer = find_viewer(request)
    email = mine = None
    if viewer is not None:
        mine = load_contract_detail_engagement_snapshot_safe(user_id=viewer.user.id, slug=slug)
        with session_scope() as session:
            email = load_email_status(session, viewer.user)
    playground_href, playground_error = _playground_link(found)
    pinned = None if found.selected_version_is_latest_public else found.selected_version
    source_query = urlencode({"version": found.selected_version or ""})
    return page(
        request,
        "contract.html",
        title=found.display_name,
        section="contracts",
        contract=found,
        email=email,
        mine=mine,
        page_path=build_contract_detail_path(found.slug, semantic_version=pinned),
        source_href=f"/contracts/{found.slug}/source?{source_query}",
        playground_href=playground_href,
        playground_error=playground_error,
    )


def _contract_missing(request: Request) -> Response:
    return message(
        request,
        "Contract not found",
        "It or this version may be unpublished, or the address may be wrong.",
        ("Browse contracts", BROWSE_ROUTE),
        status_code=404,
        section="contracts",
    )


def _playground_link(found: ContractDetailSnapshot) -> tuple[str, str]:
    try:
        href = build_playground_url(
            base_url=get_settings().playground_url,
            contract_name=found.contract_name,
            source_code=found.selected_version_source_code,
        )
    except ValueError as error:
        return "", str(error)
    return href, ""


@router.get("/contracts/{slug}/source")
def contract_source(request: Request, slug: str, version: str | None = None) -> Response:
    """Download the source of one version."""
    found = load_public_contract_detail_snapshot_safe(slug=slug, semantic_version=version)
    if not found.selected_version_source_code:
        return _contract_missing(request)
    name = re.sub(r"[^\w.-]+", "_", f"{found.contract_name}-{found.selected_version}", flags=re.A)
    return Response(
        found.selected_version_source_code,
        media_type="text/x-python",
        headers={"Content-Disposition": f'attachment; filename="{name}.py"'},
    )


@router.post("/contracts/{slug}/star")
def star(slug: str, form: Form, viewer: SignedIn) -> Response:
    """Save a contract as a favorite, or stop doing so."""
    try:
        with session_scope() as session:
            result = toggle_contract_star(
                session=session, user_id=viewer.user.id, contract_slug=slug
            )
    except ContractStarServiceError as error:
        return redirect(safe_next(form.get("next")), engagement_error=str(error))
    saved = "Saved to favorites." if result.starred_by_user else "Removed from favorites."
    return redirect(safe_next(form.get("next")), engagement=saved)


@router.post("/contracts/{slug}/rating")
def rate(slug: str, form: Form, viewer: SignedIn) -> Response:
    """Rate a contract, or change the rating."""
    try:
        with session_scope() as session:
            result = submit_contract_rating(
                session=session,
                user_id=viewer.user.id,
                contract_slug=slug,
                score=form.get("score", ""),
            )
    except ContractRatingServiceError as error:
        return redirect(safe_next(form.get("next")), engagement_error=str(error))
    saved = "Rating updated." if result.updated_existing else "Rating saved."
    return redirect(safe_next(form.get("next")), engagement=saved)


@router.get("/developers")
def developers(
    request: Request, sort: str | None = None, timeframe: str | None = None, window: str = ""
) -> Response:
    """Rank the people behind the contracts."""
    board = load_public_developer_leaderboard_snapshot_safe(
        sort=sort, timeframe=timeframe, activity_window_days=window or None
    )
    return page(
        request,
        "developers.html",
        title="Developers",
        section="developers",
        board=board,
        windows=ACTIVITY_WINDOWS,
        activity=_activity,
    )


@router.get("/developers/{username}")
def developer(request: Request, username: str) -> Response:
    """Show one developer and what they published."""
    person = load_public_developer_profile_snapshot_safe(username=username)
    if not person.found:
        return message(
            request,
            "Developer not found",
            "This profile does not exist, or the address may be wrong.",
            ("Show all developers", DEVELOPER_LEADERBOARD_ROUTE),
            status_code=404,
            section="developers",
        )
    stars = build_contract_rating_display(
        average_rating=person.weighted_average_rating, rating_count=person.total_rating_count
    )
    return page(
        request,
        "developer.html",
        title=person.display_name or f"@{person.username}",
        section="developers",
        person=person,
        secondary=f"@{person.username}",
        stars=stars,
        activity=_activity,
    )


def _activity(person) -> str:
    return (
        f"{person.recent_publish_count} publishes • {person.recent_stars_received} stars • "
        f"{person.recent_rating_count} ratings"
    )
