"""Pages for administrators: contracts with their versions and relations, and the catalog itself."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict

from fastapi import APIRouter, Request
from starlette.responses import Response

from contracting_hub.database import session_scope
from contracting_hub.models import ContractNetwork, ContractRelationType, LintStatus
from contracting_hub.services.admin_catalog_operations import (
    AdminCatalogOperationsError,
    create_admin_category,
    delete_admin_category,
    load_admin_catalog_operations_snapshot_safe,
    set_admin_contract_featured_state,
    update_admin_category,
)
from contracting_hub.services.admin_contract_editor import (
    AdminContractEditorServiceError,
    AdminContractEditorSnapshot,
    create_admin_contract_metadata,
    load_admin_contract_editor_snapshot_safe,
    update_admin_contract_metadata,
)
from contracting_hub.services.admin_contract_relations import (
    AdminContractRelationManagerServiceError,
    create_admin_contract_relation,
    delete_admin_contract_relation,
    format_admin_contract_relation_type_label,
    load_admin_contract_relation_manager_snapshot_safe,
    update_admin_contract_relation,
)
from contracting_hub.services.admin_contract_versions import (
    AdminContractVersionManagerServiceError,
    AdminContractVersionPreview,
    create_admin_contract_version,
    format_admin_version_timestamp,
    load_admin_contract_version_manager_snapshot_safe,
    preview_admin_contract_version,
)
from contracting_hub.services.admin_contracts import (
    AdminContractActionError,
    AdminContractIndexSnapshot,
    archive_admin_contract,
    delete_admin_contract,
    load_admin_contract_index_snapshot_safe,
    publish_admin_contract,
)
from contracting_hub.services.contract_versions import ContractVersionServiceError
from contracting_hub.utils.meta import (
    ADMIN_CONTRACT_CREATE_ROUTE,
    ADMIN_CONTRACTS_ROUTE,
    ADMIN_OPERATIONS_ROUTE,
    build_admin_contract_edit_path,
    build_admin_contract_relations_path,
    build_admin_contract_versions_path,
)
from contracting_hub.web.account import REJECTED, field_errors
from contracting_hub.web.labels import status_badge
from contracting_hub.web.render import message, page
from contracting_hub.web.session import (
    Admin,
    Form,
    Viewer,
    blank_filled,
    redirect,
    safe_next,
)

router = APIRouter()

CATEGORY_FIELDS = ("name", "slug", "description", "sort_order")
EDITOR_FIELDS = (
    "slug",
    "contract_name",
    "display_name",
    "short_summary",
    "long_description",
    "author_user_id",
    "author_label",
    "featured",
    "license_name",
    "documentation_url",
    "source_repository_url",
    "network",
    "primary_category_id",
)
EDITOR_ERROR_FIELDS = (*EDITOR_FIELDS, "author_assignment", "secondary_category_ids")
VERSION_FIELDS = ("semantic_version", "source_code", "changelog")
RELATION_FIELDS = ("relation_type", "target_contract_id", "note")
NETWORKS = [
    ("", "Not tied to a network"),
    *((network.value, network.value.title()) for network in ContractNetwork),
]
RELATION_TYPES = [
    ("", "Select relation type"),
    *(
        (kind.value, format_admin_contract_relation_type_label(kind))
        for kind in (
            ContractRelationType.DEPENDS_ON,
            ContractRelationType.COMPANION,
            ContractRelationType.EXAMPLE_FOR,
            ContractRelationType.EXTENDS,
            ContractRelationType.SUPERSEDES,
        )
    ),
]


def _admin_page(request: Request, template: str, **context: object) -> Response:
    context |= {texts: blank_filled(context.get(texts, {})) for texts in ("form", "errors")}
    return page(request, template, section="admin", **context)


def _contract_missing(request: Request) -> Response:
    return message(
        request,
        "Contract not found",
        "The requested contract could not be found.",
        ("Show all contracts", ADMIN_CONTRACTS_ROUTE),
        status_code=404,
        section="admin",
    )


def _texts(form: Mapping[str, str], fields: tuple[str, ...]) -> dict[str, str]:
    return {field: form.get(field, "") for field in fields}


# Every contract


@router.get(ADMIN_CONTRACTS_ROUTE)
def contracts(
    request: Request, viewer: Admin, query: str = "", status: str = "", featured: str = ""
) -> Response:
    """List every contract, whatever its status."""
    found = load_admin_contract_index_snapshot_safe(
        session_token=viewer.session_token,
        query=query or None,
        status_filter=status or None,
        featured_filter=featured or None,
    )
    return _admin_page(
        request,
        "admin_contracts.html",
        title="Admin Contracts",
        test_id="admin-contract",
        heading="All contracts",
        intro="Publish, archive or edit any contract in the catalog.",
        contracts=found,
        empty_hint=_empty_hint(found),
        here=f"{request.url.path}?{request.url.query}",
    )


def _empty_hint(found: AdminContractIndexSnapshot) -> str:
    if found.query or found.featured_filter != "all":
        return "Broaden the search or featured filter to bring more contracts back into view."
    if found.status_filter != "all":
        return "No contracts currently match this lifecycle tab."
    return "Seed or create contracts to start populating the admin catalog."


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/publish")
def publish_contract(slug: str, form: Form, viewer: Admin) -> Response:
    done = "Contract published and restored to the public catalog."
    return _change_contract(publish_admin_contract, slug, form, viewer, done)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/archive")
def archive_contract(slug: str, form: Form, viewer: Admin) -> Response:
    done = "Contract archived while preserving its version history."
    return _change_contract(archive_admin_contract, slug, form, viewer, done)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/delete")
def delete_contract(slug: str, form: Form, viewer: Admin) -> Response:
    return _change_contract(delete_admin_contract, slug, form, viewer, "Contract deleted.")


def _change_contract(
    change: Callable[..., object], slug: str, form: Form, viewer: Viewer, done: str
) -> Response:
    back = safe_next(form.get("next"))
    try:
        with session_scope() as session:
            change(session=session, session_token=viewer.session_token, contract_slug=slug)
    except AdminContractActionError as error:
        return redirect(back, contracts_error=str(error))
    return redirect(back, contracts=done)


# Categories, featured contracts and the audit log


def _operations_page(
    request: Request, viewer: Viewer, edit: int | None, **context: object
) -> Response:
    state = load_admin_catalog_operations_snapshot_safe(session_token=viewer.session_token)
    open_category = next((item for item in state.categories if item.category_id == edit), None)
    saved = asdict(open_category) if open_category else {"sort_order": "0"}
    form = {field: saved.get(field) or "" for field in CATEGORY_FIELDS}
    form["sort_order"] = str(saved["sort_order"])
    return _admin_page(
        request,
        "admin_operations.html",
        title="Admin Catalog Operations",
        test_id="admin-catalog",
        heading="Catalog operations",
        intro="Categories, featured contracts and the record of every admin change.",
        catalog_state=state,
        editing=open_category is not None,
        **{"form": form, **context},
    )


@router.get(ADMIN_OPERATIONS_ROUTE)
def operations(request: Request, viewer: Admin, edit: int | None = None) -> Response:
    return _operations_page(request, viewer, edit)


@router.post(ADMIN_OPERATIONS_ROUTE)
def save_category(request: Request, form: Form, viewer: Admin, edit: int | None = None) -> Response:
    """Create a category, or change the one that is being edited."""
    values = _texts(form, CATEGORY_FIELDS)
    try:
        with session_scope() as session:
            if edit is None:
                create_admin_category(session=session, session_token=viewer.session_token, **values)
            else:
                update_admin_category(
                    session=session,
                    session_token=viewer.session_token,
                    category_id=edit,
                    **values,
                )
    except AdminCatalogOperationsError as error:
        errors = field_errors(error, *CATEGORY_FIELDS)
        return _operations_page(
            request, viewer, edit, form=values, errors=errors, status_code=REJECTED
        )
    done = "Category created." if edit is None else "Category updated."
    return redirect(ADMIN_OPERATIONS_ROUTE, categories=done)


@router.post(ADMIN_OPERATIONS_ROUTE + "/categories/{category_id}/delete")
def delete_category(category_id: int, viewer: Admin) -> Response:
    try:
        with session_scope() as session:
            delete_admin_category(
                session=session, session_token=viewer.session_token, category_id=category_id
            )
    except AdminCatalogOperationsError as error:
        return redirect(ADMIN_OPERATIONS_ROUTE, categories_error=str(error))
    return redirect(ADMIN_OPERATIONS_ROUTE, categories="Category deleted.")


@router.post(ADMIN_OPERATIONS_ROUTE + "/featured/{slug}")
def feature_contract(slug: str, form: Form, viewer: Admin) -> Response:
    """Give a contract its place on the home page, or take it away."""
    featured = form.get("featured") == "yes"
    try:
        with session_scope() as session:
            set_admin_contract_featured_state(
                session=session,
                session_token=viewer.session_token,
                contract_slug=slug,
                featured=featured,
            )
    except AdminCatalogOperationsError as error:
        return redirect(ADMIN_OPERATIONS_ROUTE, featured_error=str(error))
    done = "added to" if featured else "removed from"
    return redirect(ADMIN_OPERATIONS_ROUTE, featured=f"Contract {done} featured content.")


# One contract: details


def _saved_details(contract: AdminContractEditorSnapshot) -> dict[str, str]:
    values = {field: getattr(contract, field) for field in EDITOR_FIELDS}
    texts = {field: "" if value is None else str(value) for field, value in values.items()}
    return {**texts, "featured": "yes" if contract.featured else "no", "tags": contract.tags_text}


def _editor_page(request: Request, viewer: Viewer, slug: str | None, **context: object) -> Response:
    try:
        contract = load_admin_contract_editor_snapshot_safe(
            session_token=viewer.session_token, contract_slug=slug
        )
    except AdminContractEditorServiceError:
        return _contract_missing(request)
    if slug is None:
        words = {
            "title": "Create Contract",
            "heading": "Create contract",
            "intro": "Create a draft contract shell, organize it in the taxonomy, and assign the "
            "intended author before adding versions.",
        }
    else:
        words = {
            "title": "Edit Contract",
            "heading": f"Edit {contract.display_name}",
            "intro": "Update catalog metadata, taxonomy, tags, featured state, and author "
            "assignment without touching immutable version history.",
        }
    authors = [
        (str(option.user_id), f"{option.display_label} - {option.secondary_label}")
        for option in contract.author_options
    ]
    categories = [(str(option.category_id), option.name) for option in contract.category_options]
    saved = {
        "form": _saved_details(contract),
        "chosen": [str(category) for category in contract.secondary_category_ids],
    }
    return _admin_page(
        request,
        "admin_contract_editor.html",
        test_id="admin-contract-editor",
        contract=contract,
        status=contract.status,
        authors=[("", "No hub account"), *authors],
        categories=[("", "Select a category"), *categories],
        networks=NETWORKS,
        **words,
        **{**saved, **context},
    )


@router.get(ADMIN_CONTRACT_CREATE_ROUTE)
def new_contract(request: Request, viewer: Admin) -> Response:
    return _editor_page(request, viewer, None)


@router.get(ADMIN_CONTRACTS_ROUTE + "/{slug}/edit")
def edit_contract(request: Request, slug: str, viewer: Admin) -> Response:
    return _editor_page(request, viewer, slug)


@router.post(ADMIN_CONTRACT_CREATE_ROUTE)
def create_contract(request: Request, form: Form, viewer: Admin) -> Response:
    return _save_contract(request, form, viewer, None)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/edit")
def update_contract(request: Request, slug: str, form: Form, viewer: Admin) -> Response:
    return _save_contract(request, form, viewer, slug)


def _save_contract(request: Request, form: Form, viewer: Viewer, slug: str | None) -> Response:
    """Create a draft, or change what the catalog says about a contract."""
    values = _texts(form, EDITOR_FIELDS)
    if slug is not None:
        values["slug"] = slug
    chosen = form.getlist("secondary_category_ids")
    primary = values["primary_category_id"]
    details = {
        **values,
        "author_user_id": values["author_user_id"] or None,
        "primary_category_id": primary or None,
        "secondary_category_ids": [category for category in chosen if category != primary],
        "tags_text": form.get("tags", ""),
    }
    try:
        with session_scope() as session:
            if slug is None:
                contract = create_admin_contract_metadata(
                    session=session, session_token=viewer.session_token, **details
                )
            else:
                contract = update_admin_contract_metadata(
                    session=session,
                    session_token=viewer.session_token,
                    contract_slug=slug,
                    **details,
                )
            path = build_admin_contract_edit_path(contract.slug)
    except AdminContractEditorServiceError as error:
        return _editor_page(
            request,
            viewer,
            slug,
            form={**values, "tags": details["tags_text"]},
            chosen=chosen,
            errors=field_errors(error, *EDITOR_ERROR_FIELDS),
            status_code=REJECTED,
        )
    return redirect(path, **({} if slug is None else {"editor": "Contract metadata updated."}))


# One contract: versions


def _versions_page(
    request: Request,
    viewer: Viewer,
    slug: str,
    preview: AdminContractVersionPreview | None = None,
    **context: object,
) -> Response:
    try:
        contract = load_admin_contract_version_manager_snapshot_safe(
            session_token=viewer.session_token, contract_slug=slug
        )
    except AdminContractVersionManagerServiceError:
        return _contract_missing(request)
    return _admin_page(
        request,
        "admin_contract_versions.html",
        title="Contract Versions",
        test_id="admin-contract-version",
        heading=f"Manage versions for {contract.display_name}",
        intro="Add immutable source snapshots, inspect lint and diff previews, and choose when a "
        "new release should enter the public catalog.",
        contract=contract,
        status=contract.contract_status,
        moment=format_admin_version_timestamp,
        preview=preview,
        preview_summary=_preview_summary(preview) if preview else "",
        **context,
    )


def _preview_summary(preview: AdminContractVersionPreview) -> str:
    """Say what the lint result means for saving this version."""
    if not preview.has_lint_report:
        return preview.lint_unavailable_message or "The lint report is not available."
    if preview.lint_status is LintStatus.FAIL:
        return (
            "Blocking lint issues were detected. "
            "Save a draft to iterate, or fix them before publishing."
        )
    if preview.lint_status is LintStatus.WARN:
        return "Non-blocking lint warnings were detected for the current source draft."
    return "No lint issues were reported for the current source draft."


@router.get(ADMIN_CONTRACTS_ROUTE + "/{slug}/versions")
def versions(request: Request, slug: str, viewer: Admin) -> Response:
    return _versions_page(request, viewer, slug)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/versions")
def add_version(request: Request, slug: str, form: Form, viewer: Admin) -> Response:
    """Preview, save or publish the source in the form."""
    values = _texts(form, VERSION_FIELDS)
    step = form.get("step")
    version = {"session_token": viewer.session_token, "contract_slug": slug, **values}
    try:
        with session_scope() as session:
            if step not in {"draft", "publish"}:
                preview = preview_admin_contract_version(session=session, **version)
                return _versions_page(request, viewer, slug, preview, form=values)
            saved = create_admin_contract_version(
                session=session, publish_now=step == "publish", **version
            )
            number = saved.semantic_version
    except (AdminContractVersionManagerServiceError, ContractVersionServiceError) as error:
        errors = field_errors(error, *VERSION_FIELDS)
        return _versions_page(
            request, viewer, slug, form=values, errors=errors, status_code=REJECTED
        )
    done = "Published version" if step == "publish" else "Saved draft version"
    return redirect(build_admin_contract_versions_path(slug), versions=f"{done} {number}.")


# One contract: relations


def _relations_page(
    request: Request, viewer: Viewer, slug: str, edit: int | None, **context: object
) -> Response:
    try:
        contract = load_admin_contract_relation_manager_snapshot_safe(
            session_token=viewer.session_token, contract_slug=slug
        )
    except AdminContractRelationManagerServiceError:
        return _contract_missing(request)
    relation = next((row for row in contract.outgoing_relations if row.relation_id == edit), None)
    if relation is not None:
        saved = {
            "relation_type": relation.relation_type.value,
            "target_contract_id": str(relation.counterpart_contract_id),
            "note": relation.note or "",
        }
        context = {"form": saved, **context}
    elif edit is not None:
        gone = {"form": "The selected relation is no longer available."}
        context = {"errors": gone, **context}
    targets = [
        (
            str(option.contract_id),
            f"{option.display_name} ({option.contract_name}) - {status_badge(option.status)[0]}",
        )
        for option in contract.target_options
    ]
    return _admin_page(
        request,
        "admin_contract_relations.html",
        title="Contract Relations",
        test_id="admin-contract-relation",
        heading=f"Manage relations for {contract.display_name}",
        intro="Create and maintain typed links from this contract to related entries, then review "
        "incoming context without leaving the admin workspace.",
        contract=contract,
        status=contract.contract_status,
        editing=relation is not None,
        relation_types=RELATION_TYPES,
        targets=[("", "Select related contract"), *targets],
        **context,
    )


@router.get(ADMIN_CONTRACTS_ROUTE + "/{slug}/relations")
def relations(request: Request, slug: str, viewer: Admin, edit: int | None = None) -> Response:
    return _relations_page(request, viewer, slug, edit)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/relations")
def save_relation(
    request: Request, slug: str, form: Form, viewer: Admin, edit: int | None = None
) -> Response:
    """Link this contract to another one, or change the link that is being edited."""
    values = _texts(form, RELATION_FIELDS)
    relation = {"session_token": viewer.session_token, "contract_slug": slug, **values}
    try:
        with session_scope() as session:
            if edit is None:
                create_admin_contract_relation(session=session, **relation)
            else:
                update_admin_contract_relation(session=session, relation_id=edit, **relation)
    except AdminContractRelationManagerServiceError as error:
        errors = field_errors(error, *RELATION_FIELDS)
        return _relations_page(
            request, viewer, slug, edit, form=values, errors=errors, status_code=REJECTED
        )
    done = "Relation added." if edit is None else "Relation updated."
    return redirect(build_admin_contract_relations_path(slug), relations=done)


@router.post(ADMIN_CONTRACTS_ROUTE + "/{slug}/relations/{relation_id}/delete")
def delete_relation(slug: str, relation_id: int, viewer: Admin) -> Response:
    back = build_admin_contract_relations_path(slug)
    try:
        with session_scope() as session:
            delete_admin_contract_relation(
                session=session,
                session_token=viewer.session_token,
                contract_slug=slug,
                relation_id=relation_id,
            )
    except AdminContractRelationManagerServiceError as error:
        return redirect(back, relations_error=str(error))
    return redirect(back, relations="Relation removed.")
