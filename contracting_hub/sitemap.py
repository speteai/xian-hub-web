"""The sitemap: every page a search engine may list, read from the catalog on each request."""

from xml.etree.ElementTree import Element, SubElement, tostring

from sqlmodel import Session
from starlette.requests import Request
from starlette.responses import Response

from contracting_hub.config import get_settings
from contracting_hub.database import session_scope
from contracting_hub.repositories import ContractRepository
from contracting_hub.services.package_catalog import matching_releases
from contracting_hub.utils.meta import (
    BROWSE_ROUTE,
    DEVELOPER_LEADERBOARD_ROUTE,
    HOME_ROUTE,
    build_contract_detail_path,
)

SITEMAP_ROUTE = "/sitemap.xml"
NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _public_paths(session: Session) -> list[str]:
    return [
        HOME_ROUTE,
        BROWSE_ROUTE,
        DEVELOPER_LEADERBOARD_ROUTE,
        *(f"/packages/{release.package.slug}" for release in matching_releases(session)),
        *(
            build_contract_detail_path(contract.slug)
            for contract in ContractRepository(session).list_contracts()
        ),
    ]


def sitemap(_: Request) -> Response:
    """Answer with full addresses. The format allows no others, so it needs the public one."""
    site = get_settings().public_url
    if not site:
        return Response(status_code=404)
    root = Element("urlset", xmlns=NAMESPACE)
    with session_scope() as session:
        for path in _public_paths(session):
            SubElement(SubElement(root, "url"), "loc").text = site + path
    return Response(
        tostring(root, encoding="utf-8", xml_declaration=True), media_type="application/xml"
    )
