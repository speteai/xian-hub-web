"""The words and tones every page uses for numbers, dates, people and status."""

from __future__ import annotations

from collections.abc import Mapping

from markupsafe import Markup

from contracting_hub.models import LintStatus, PublicationStatus
from contracting_hub.utils import build_contract_rating_display, format_contract_calendar_date

_PUBLICATION_TONES = {
    PublicationStatus.PUBLISHED: "success",
    PublicationStatus.DEPRECATED: "warning",
    PublicationStatus.ARCHIVED: "warning",
}
_LINT_BADGES = {
    LintStatus.PASS: ("Pass", "success"),
    LintStatus.WARN: ("Warn", "warning"),
    LintStatus.FAIL: ("Fail", "danger"),
}
_ERROR_BADGE = ("Error", "danger")
_WARNING_BADGE = ("Warning", "warning")
_SEVERITY_BADGES = {
    "error": _ERROR_BADGE,
    "fatal": _ERROR_BADGE,
    "warn": _WARNING_BADGE,
    "warning": _WARNING_BADGE,
}


def count(number: int, one: str, many: str | None = None) -> str:
    """Return "1 star" or "2 stars"."""
    return f"{number} {one if number == 1 else many or one + 's'}"


def initials(name: str) -> str:
    """Return up to two letters that stand for a person."""
    return "".join(part[0] for part in name.replace("@", " ").split()[:2]).upper() or "?"


def status_badge(status: PublicationStatus | str | None) -> tuple[str, str]:
    """Return the label and tone of a publication status."""
    label = (
        "Pending" if status is None else PublicationStatus(status).value.replace("_", " ").title()
    )
    return label, _PUBLICATION_TONES.get(status, "")


def lint_badge(status: LintStatus | None) -> tuple[str, str]:
    """Return the label and tone of a lint result."""
    return _LINT_BADGES.get(status, ("Unavailable", ""))


def severity_badge(severity: str) -> tuple[str, str]:
    """Return the label and tone of one lint finding."""
    return _SEVERITY_BADGES.get(severity.strip().lower(), ("Info", ""))


def finding_place(line: int | None, column: int | None) -> str:
    """Name the finding's place; the linter reports 0 for a position it does not know."""
    if line is None or line <= 0:
        return "General finding"
    return f"Line {line}" if column is None or column <= 0 else f"Line {line}, Column {column}"


def rating(average: float | None, ratings: int, empty: str = "No ratings yet") -> str:
    """Return "4.5 avg · 2 ratings"."""
    display = build_contract_rating_display(average_rating=average, rating_count=ratings)
    return empty if display.empty else f"{display.headline} · {display.detail}"


def lint_summary(status: LintStatus | None, issues: int) -> str:
    """Say in one sentence what the lint result means for somebody who wants to reuse a contract."""
    if status is None:
        return "Stored lint findings are available, but the summary status is unavailable."
    if issues == 0:
        return "No lint issues were reported for this public release."
    if status is LintStatus.FAIL:
        return "Blocking lint issues were detected and should be reviewed before reuse."
    if status is LintStatus.WARN:
        return "Non-blocking lint warnings were detected for this public release."
    return "Review the lint findings captured for this public release."


def attributes(values: Mapping[str, object]) -> Markup:
    """Write HTML attributes. True stands alone; False and None leave the attribute out."""
    given = [
        (name, value) for name, value in values.items() if value is not None and value is not False
    ]
    return Markup("").join(
        Markup(" {}").format(name) if value is True else Markup(' {}="{}"').format(name, value)
        for name, value in given
    )


FILTERS = {
    "attributes": attributes,
    "count": count,
    "initials": initials,
    "date": format_contract_calendar_date,
    "status_badge": status_badge,
    "lint_badge": lint_badge,
    "severity_badge": severity_badge,
}
