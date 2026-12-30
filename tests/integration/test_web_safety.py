"""What keeps a page from being misused, and what keeps it fast."""

import re

import pytest

from contracting_hub.web.render import STATIC_DIR
from tests.integration.conftest import PASSWORD

CSS = (STATIC_DIR / "hub.css").read_text()


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"sec-fetch-site": "same-origin"}, 303),
        ({"sec-fetch-site": "none"}, 303),
        ({"sec-fetch-site": "same-site"}, 403),
        ({"sec-fetch-site": "cross-site"}, 403),
        ({"origin": "http://hub.test"}, 303),
        ({"origin": "http://evil.test"}, 403),
        ({"origin": "null"}, 403),
        ({}, 303),
    ],
)
def test_only_pages_of_this_site_can_act_for_a_visitor(erin, headers, status) -> None:
    answer = erin.post("/contracts/vault/star", headers=headers, follow_redirects=False)
    assert answer.status_code == status


def test_pages_run_only_their_own_script_and_appear_in_no_frame(client) -> None:
    page = client.get("/")
    policy = page.headers["content-security-policy"]
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert "script-src" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    assert re.findall(r"<script[^>]*>", page.text) == re.findall(
        r'<script src="/static/hub\.js\?v=\w+">', page.text
    )
    assert not re.search(r"<[^>]+\son\w+=", page.text)


def test_pages_stay_private_and_files_are_kept(client) -> None:
    page = client.get("/")
    assert page.headers["cache-control"] == "private, no-cache"
    for address in re.findall(r'(?:href|src)="(/static/[^"]+)"', page.text):
        assert "immutable" in client.get(address).headers["cache-control"]
    assert "immutable" not in client.get("/static/hub.css").headers["cache-control"]


@pytest.mark.parametrize("path", ["/", "/contracts/escrow", "/nowhere"])
def test_a_page_can_be_checked_without_loading_it(client, path) -> None:
    whole, head = client.get(path), client.head(path)
    assert (head.status_code, head.headers["content-type"]) == (
        whole.status_code,
        whole.headers["content-type"],
    )


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_a_page_that_only_shows_something_refuses_other_methods(client, method) -> None:
    assert client.request(method, "/contracts/escrow").status_code == 405


def test_a_broken_message_cookie_is_ignored(client) -> None:
    for value in ("%7B", "%5B1%5D", "x"):
        client.cookies.set("contracting_hub_flash", value, domain="hub.test")
        assert client.get("/").status_code == 200


def test_a_large_contract_source_fits_into_the_form(admin) -> None:
    source = "# " + "x" * 900_000 + "\n"
    form = {"semantic_version": "9.0.0", "source_code": source, "step": "draft"}
    answer = admin.post("/admin/contracts/escrow/versions", data=form)
    assert answer.status_code in {200, 422} and PASSWORD not in answer.text


def test_the_style_sheet_ships_with_every_token_and_file_it_uses() -> None:
    used = set(re.findall(r"var\((--hub-[\w-]+)", CSS))
    assert used <= set(re.findall(r"(--hub-[\w-]+)\s*:", CSS)) | {"--hub-gap"}
    files = re.findall(r"url\(\"?(fonts/[^)\"]+)", CSS)
    assert files
    for name in files:
        assert (STATIC_DIR / name).is_file(), name


def test_dark_mode_restates_every_colour() -> None:
    light, dark = (
        set(
            re.findall(
                r"(--hub-color-[\w-]+):", CSS[CSS.index(start) : CSS.index("}", CSS.index(start))]
            )
        )
        for start in (":root {", ".dark {")
    )
    assert light == dark
