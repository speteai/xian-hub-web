"""The admin workspace and who gets into it."""

import re
from dataclasses import replace

import pytest
from fastapi.routing import APIRoute
from sqlmodel import select

from contracting_hub.models import (
    Category,
    Contract,
    ContractRelation,
    LintStatus,
    PublicationStatus,
)
from contracting_hub.services.admin_contract_versions import (
    AdminContractVersionLintFinding,
    AdminContractVersionPreview,
)
from contracting_hub.web import admin as web_admin
from contracting_hub.web.admin import router
from tests.integration.conftest import words

ROUTES = [
    (method, re.sub(r"\{\w+\}", "1", route.path))
    for route in router.routes
    if isinstance(route, APIRoute)
    for method in sorted(route.methods)
]
NEW = {
    "slug": "settlement",
    "contract_name": "con_settlement",
    "display_name": "Settlement",
    "short_summary": "Curated settlement workflow.",
    "long_description": "Coordinates approvals.",
    "author_label": "Treasury Ops",
    "featured": "no",
    "primary_category_id": "1",
    "tags": "settlement, vault",
}
SOURCE = "@export\ndef settle():\n    return 'done'\n"


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_no_admin_page_or_action_opens_for_others(client, erin, method, path) -> None:
    turned_away = erin.request(method, path, follow_redirects=False)
    assert (turned_away.status_code, turned_away.headers["location"]) == (303, "/")
    erin.cookies.clear()
    assert (
        client.request(method, path, follow_redirects=False)
        .headers["location"]
        .startswith("/login")
    )


def test_the_index_filters_by_status_text_and_placement(admin) -> None:
    page = admin.get("/admin/contracts")
    said = words(page, "admin-contract-results")
    assert "5 contracts" in said and "Draft-only shell." in said
    archived = admin.get("/admin/contracts", params={"status": "archived"})
    assert "1 contract " in words(archived, "admin-contract-results")
    featured = admin.get("/admin/contracts", params={"featured": "featured", "query": "escrow"})
    assert "Escrow Toolkit" not in words(featured, "admin-contract-results")

    def hint(**filters: str) -> str:
        return words(admin.get("/admin/contracts", params=filters), "admin-contract-results")

    assert "Broaden the search" in hint(query="zzz")
    assert "No contracts currently match this lifecycle tab." in hint(status="deprecated")


def test_an_empty_catalog_invites_to_create_a_contract(admin, catalog_db) -> None:
    for contract in catalog_db.exec(select(Contract)):
        contract.status = PublicationStatus.DRAFT
    catalog_db.commit()
    page = admin.get("/admin/operations")
    assert "No public contracts yet" in words(page)


def test_contracts_change_their_status_where_the_list_was(admin) -> None:
    here = "/admin/contracts?status=published"

    def act(slug: str, action: str):
        return admin.post(f"/admin/contracts/{slug}/{action}", data={"next": here})

    archived = act("vault", "archive")
    assert "Contract archived while preserving its version history." in words(archived)
    assert str(archived.url) == f"http://hub.test{here}"
    assert admin.get("/contracts/vault").status_code == 404
    assert "Contract published and restored" in words(act("vault", "publish"))
    assert "Contract deleted." in words(act("draft-escrow", "delete"))
    refused = act("escrow", "delete")
    assert 'class="hub-banner error"' in refused.text


def test_a_contract_grows_from_a_draft_to_a_public_release(admin, catalog_db) -> None:
    form = admin.get("/admin/contracts/new")
    assert "Create draft contract" in words(form) and "Contract workspace" not in form.text
    created = admin.post("/admin/contracts/new", data=NEW)
    assert created.url.path == "/admin/contracts/settlement/edit"
    assert 'value="settlement, vault"' in created.text

    path = "/admin/contracts/settlement/versions"
    draft = {"semantic_version": "1.0.0", "source_code": SOURCE.replace("\n", "\r\n")}
    preview = admin.post(path, data={**draft, "step": "preview"})
    assert "This preview can be published immediately." in words(preview)
    assert "No lint issues were reported" in words(preview, "admin-contract-version-lint-preview")
    assert "First public release" in words(preview, "admin-contract-version-diff-preview")
    assert "0 saved versions" in words(preview) and "def settle()" in preview.text

    saved = admin.post(path, data={**draft, "step": "draft"})
    assert "Saved draft version 1.0.0." in words(saved) and "1 saved version" in words(saved)
    again = admin.post(path, data={**draft, "step": "draft"})
    assert again.status_code == 422 and 'id="version-semantic-version-error"' in again.text
    published = admin.post(
        path,
        data={**draft, "semantic_version": "1.1.0", "changelog": "Now public."}
        | {"step": "publish"},
    )
    assert "Published version 1.1.0." in words(published)

    # Browsers send every line break as CRLF; the stored source is what was typed.
    assert admin.get("/contracts/settlement/source").text == SOURCE


def test_a_source_that_fails_the_linter_cannot_be_published(admin) -> None:
    path = "/admin/contracts/escrow/versions"
    broken = {"semantic_version": "3.0.0", "source_code": "import os\n\ndef private():\n    pass\n"}
    preview = admin.post(path, data={**broken, "step": "preview"})
    assert "Blocking lint issues were detected." in words(preview)
    assert "Publishing is blocked" in words(preview)
    assert re.search(r'value="publish"[^>]* disabled', preview.text)
    assert admin.post(path, data={**broken, "step": "publish"}).status_code == 422
    assert "3.0.0" not in words(admin.get(path), "admin-contract-version-history")


def test_a_source_with_a_warning_can_be_published(admin, monkeypatch) -> None:
    preview = AdminContractVersionPreview(
        semantic_version="3.0.0",
        changelog=None,
        previous_version="2.0.0",
        has_lint_report=True,
        lint_status=LintStatus.WARN,
        lint_summary={"error_count": 0, "warning_count": 1, "info_count": 0},
        lint_findings=(AdminContractVersionLintFinding("warning", 2, None, "Unused name."),),
        lint_unavailable_message=None,
        diff_summary={"has_previous_version": True, "has_changes": False}
        | {"added_lines": 0, "removed_lines": 0},
        unified_diff=None,
        can_publish=True,
    )
    path = "/admin/contracts/escrow/versions"

    def show(shown: AdminContractVersionPreview) -> str:
        monkeypatch.setattr(web_admin, "preview_admin_contract_version", lambda **_: shown)
        return words(admin.post(path, data={}), "admin-contract-version-editor")

    said = show(preview)
    assert "Non-blocking lint warnings were detected" in said and "Unused name." in said
    assert "1 warning" in said and "Versions 2.0.0 and 3.0.0 have the same source." in said
    missing = replace(preview, has_lint_report=False, lint_unavailable_message="No linter here.")
    assert "No linter here." in show(missing)


def test_details_change_except_the_address(admin) -> None:
    details = {**NEW, "slug": "elsewhere", "contract_name": "con_vault", "display_name": "Vault 2"}
    details |= {"featured": "yes", "network": "sandbox", "secondary_category_ids": ["1", "2"]}
    saved = admin.post("/admin/contracts/vault/edit", data=details)
    assert "Contract metadata updated." in words(saved) and "Edit Vault 2" in words(saved)
    assert re.search(r'value="vault" id="editor-slug"[^>]* disabled', saved.text)
    checked = re.findall(r'name="secondary_category_ids" value="(\d+)" checked', saved.text)
    assert checked == ["2"]  # the primary category is no second one


def test_a_package_keeps_the_name_of_its_contract(admin) -> None:
    answer = admin.post("/admin/contracts/escrow/edit", data=NEW)
    assert answer.status_code == 422
    assert "The owning package controls this contract's name" in words(answer)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"slug": "Not a slug"}, "slug"),
        ({"contract_name": "escrow"}, "contract-name"),
        ({"display_name": ""}, "display-name"),
        ({"short_summary": ""}, "short-summary"),
        ({"author_label": ""}, "author-label"),
        ({"author_user_id": "999"}, "author-label"),
        ({"primary_category_id": ""}, "primary-category-id"),
        ({"documentation_url": "ftp://x"}, "documentation-url"),
        ({"network": "moon"}, "network"),
    ],
)
def test_a_refused_contract_keeps_the_form_and_names_the_field(admin, change, field) -> None:
    answer = admin.post("/admin/contracts/new", data={**NEW, "license_name": "MIT", **change})
    assert answer.status_code == 422
    assert f'id="editor-{field}-error"' in answer.text
    assert 'value="MIT"' in answer.text


def test_relations_are_added_edited_and_removed(admin, catalog_db) -> None:
    path = "/admin/contracts/vault/relations"
    workspace = admin.get(path)
    assert "Companion" in words(workspace, "admin-contract-relation-incoming")
    assert "(con_escrow) - Published</option>" in workspace.text
    link = {"relation_type": "depends_on", "target_contract_id": "2", "note": "For audits."}
    added = admin.post(path, data=link)
    assert "Relation added." in words(added)
    assert "For audits." in words(added, "admin-contract-relation-outgoing")

    relation = catalog_db.exec(
        select(ContractRelation).where(ContractRelation.note == "For audits.")
    ).one()
    form = admin.get(path, params={"edit": relation.id})
    assert "Edit outgoing relation" in words(form)
    assert '<option value="depends_on" selected>' in form.text
    updated = admin.post(f"{path}?edit={relation.id}", data={**link, "relation_type": "extends"})
    assert "Relation updated." in words(updated) and "Extends" in words(updated)
    removed = admin.post(f"{path}/{relation.id}/delete")
    assert "Relation removed." in words(removed)

    gone = admin.get(path, params={"edit": relation.id})
    assert "The selected relation is no longer available." in words(gone)
    assert 'class="hub-banner error"' in admin.post(f"{path}/{relation.id}/delete").text
    refused = admin.post(path, data={**link, "target_contract_id": ""})
    assert refused.status_code == 422 and "For audits." in refused.text
    assert 'id="relation-target-contract-id-error"' in refused.text


def test_categories_are_kept_in_order(admin, catalog_db) -> None:
    path = "/admin/operations"
    new = {"name": "Games", "slug": "games", "description": "For fun", "sort_order": "5"}
    created = admin.post(path, data=new)
    assert "Category created." in words(created)
    rows = words(created, "admin-category-manager")
    assert rows.index("Games") < rows.index("DeFi")

    category = catalog_db.exec(select(Category).where(Category.slug == "games")).one()
    form = admin.get(path, params={"edit": category.id})
    assert "Edit category" in words(form) and 'value="Games"' in form.text
    updated = admin.post(f"{path}?edit={category.id}", data={**new, "name": "Play"})
    assert "Category updated." in words(updated) and "Play" in words(updated)
    refused = admin.post(path, data={**new, "sort_order": "first"})
    assert refused.status_code == 422 and 'id="category-sort-order-error"' in refused.text
    assert "Category deleted." in words(admin.post(f"{path}/categories/{category.id}/delete"))
    assert 'class="hub-banner error"' in admin.post(f"{path}/categories/1/delete").text


def test_featuring_changes_the_start_page_and_is_recorded(admin) -> None:
    def feature(slug: str, choice: str):
        return admin.post(f"/admin/operations/featured/{slug}", data={"featured": choice})

    assert "Contract added to featured content." in words(feature("vault", "yes"))
    off = feature("escrow", "no")
    assert "Contract removed from featured content." in words(off)
    log = words(off, "admin-audit-log")
    assert "Show the recorded values" in log and "Catalog Admin" in log
    assert 'class="hub-banner error"' in feature("nope", "yes").text


@pytest.mark.parametrize("page", ["edit", "versions", "relations"])
def test_an_unknown_contract_has_no_workspace(admin, page) -> None:
    answer = admin.get(f"/admin/contracts/nope/{page}")
    assert answer.status_code == 404
    assert "The requested contract could not be found." in words(answer)
