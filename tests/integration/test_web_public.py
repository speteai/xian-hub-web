"""What everybody can read without an account."""

import re

import pytest
from sqlalchemy.exc import OperationalError
from starlette.testclient import TestClient

from contracting_hub.app import app
from contracting_hub.config import get_settings
from contracting_hub.models import Contract, ContractVersion, PublicationStatus
from contracting_hub.web import public
from tests.integration.conftest import words


def test_the_start_page_lists_packages_and_shelves_until_somebody_searches(client) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert "<title>Xian Hub</title>" in page.text
    assert "Payments" in words(page) and "Popular" in words(page)

    found = client.get("/", params={"query": "con_escrow", "kind": "product"})
    assert "Payments" in words(found) and "Popular" not in words(found)
    assert 'value="con_escrow"' in found.text
    assert "Payments" not in words(client.get("/", params={"kind": "example"}), "package-catalog")


def test_a_package_release_names_its_contracts_and_how_to_get_them(client) -> None:
    page = client.get("/packages/payments", params={"version": "3.0.0"})
    assert "<title>Payments | Xian Hub</title>" in page.text
    assert "con_escrow" in words(page)
    assert "/contracts/escrow?version=2.0.0" in page.text

    missing = client.get("/packages/payments", params={"version": "9.9.9"})
    assert missing.status_code == 404
    assert "Package release not found" in words(missing)


def test_browse_filters_count_and_keep_their_place(client) -> None:
    page = client.get("/browse", params={"sort": "alphabetical"})
    said = words(page, "browse-results")
    assert said.index("Escrow Toolkit") < said.index("Vault")
    assert "Showing 1-3 of 3" in words(page)
    assert "Draft Escrow" not in words(page) and "Archived Vault" not in words(page)
    assert "DeFi (1)" in words(page)

    none = client.get("/browse", params={"query": "zzz", "category": "defi"})
    assert "No contracts match the current browse state." in words(none)
    assert '<option value="defi" selected>' in none.text


def test_every_page_of_a_long_list_links_to_the_others_with_its_filters(client, catalog_db) -> None:
    for number in range(150):
        contract = Contract(
            slug=f"copy-{number:03}",
            contract_name=f"con_copy_{number:03}",
            display_name=f"Copy {number:03}",
            short_summary="One of many.",
            long_description="One of many.",
            author_label="Core Team",
            status=PublicationStatus.PUBLISHED,
            tags=["copy"],
        )
        version = ContractVersion(
            contract=contract,
            semantic_version="1.0.0",
            source_code="x = 1\n",
            source_hash_sha256=f"{number:064}",
            status=PublicationStatus.PUBLISHED,
        )
        catalog_db.add_all([contract, version])
        catalog_db.flush()
        contract.latest_published_version_id = version.id
    catalog_db.commit()

    page = client.get("/browse", params={"tag": "copy", "sort": "newest", "page": 4})
    links = re.findall(r'href="/browse\?tag=copy&amp;sort=newest(?:&amp;page=(\d+))?"', page.text)
    assert {"2", "3", "5", "6"} == set(links)
    assert 'aria-current="page">4<' in page.text


def test_a_contract_shows_its_source_history_and_reception(client) -> None:
    page = client.get("/contracts/escrow")
    said = words(page)
    assert "<title>Escrow | Xian Hub</title>" in page.text
    assert "2 total stars" in said and "4.5 avg · 2 ratings" in said
    assert "released escrow" in words(page, "contract-source-viewer")
    assert "1.0.0 → 2.0.0" in words(page, "contract-version-diff-viewer")
    assert "Current public release." in words(page, "contract-version-history")
    assert "1.1.0" not in said  # the draft
    assert "Vault" in words(page, "contract-related-contracts")
    assert "Alice Validator" in said and "Read documentation" in said
    assert "Log in to star and rate" in said
    assert 'data-testid="contract-playground-link"' in page.text

    old = client.get("/contracts/escrow", params={"version": "1.0.0"})
    assert "Deprecated" in words(old, "contract-detail-header")
    assert "First public release" in words(old, "contract-version-diff-viewer")
    assert "Linked from" in words(client.get("/contracts/vault"))


@pytest.mark.parametrize("path", ["/contracts/ESCROW", "/contracts/escrow/", "/developers/ALICE/"])
def test_addresses_people_type_by_hand_work(client, path) -> None:
    assert client.get(path).status_code == 200


@pytest.mark.parametrize(
    ("path", "heading"),
    [
        ("/contracts/nope", "Contract not found"),
        ("/contracts/draft-escrow", "Contract not found"),
        ("/contracts/escrow?version=1.1.0", "Contract not found"),
        ("/contracts/%C3%A4%20b", "Contract not found"),
        ("/contracts/nope/source", "Contract not found"),
        ("/developers/nobody", "Developer not found"),
        ("/nowhere", "Page not found"),
        ("/static/missing.js", "Page not found"),
        ("/static/../app.py", "Page not found"),
    ],
)
def test_what_does_not_exist_is_a_page_with_a_way_on(client, path, heading) -> None:
    page = client.get(path)
    assert page.status_code == 404
    assert heading in words(page, "page-message")
    assert "hub-button primary" in page.text


def test_the_source_downloads_under_the_name_of_the_contract(client) -> None:
    answer = client.get("/contracts/escrow/source", params={"version": "1.0.0"})
    assert answer.headers["content-disposition"] == 'attachment; filename="con_escrow-1.0.0.py"'
    assert answer.text == "@export\ndef settle_release_path():\n    return 'legacy escrow'\n"


def test_a_wrong_playground_address_is_named_instead_of_linked(client, monkeypatch) -> None:
    monkeypatch.setenv("CONTRACTING_HUB_PLAYGROUND_URL", "javascript:alert(1)")
    get_settings.cache_clear()
    page = client.get("/contracts/escrow")
    assert "javascript:alert" not in page.text
    assert "contract-playground-link" not in page.text
    assert "hub-field-error" in page.text


def test_developers_are_ranked_and_have_a_page(client) -> None:
    board = client.get("/developers", params={"timeframe": "all_time"})
    assert "Alice Validator" in words(board)
    recent = client.get("/developers", params={"timeframe": "recent", "window": "90"})
    assert '<option value="90" selected>' in recent.text

    page = client.get("/developers/alice")
    said = words(page)
    assert "Builds reusable escrow releases" in said
    assert "@alice" in said and "GitHub" in said and "1 public contract" in said


def test_text_from_the_catalog_never_becomes_markup(client, catalog_db) -> None:
    contract = catalog_db.get(Contract, 1)
    contract.display_name = contract.long_description = "<script>alert(1)</script>"
    version = catalog_db.get(ContractVersion, contract.latest_published_version_id)
    version.source_code = version.changelog = "</code><script>alert(2)</script>"
    catalog_db.commit()

    for path in ("/", "/browse", f"/contracts/{contract.slug}", "/developers/alice"):
        page = client.get(path)
        assert page.status_code == 200
        assert "<script>alert" not in page.text


def test_a_database_that_does_not_answer_is_a_page_not_a_crash(catalog_db, monkeypatch) -> None:
    def broken(*_):
        raise OperationalError("select", {}, Exception("disk I/O error"))

    monkeypatch.setattr(public, "catalog", broken)
    page = TestClient(app, raise_server_exceptions=False).get("/")
    assert page.status_code == 503
    assert "This page could not be loaded" in words(page)
    assert "disk" not in page.text
