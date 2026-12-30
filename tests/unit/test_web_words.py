"""Words, colours and addresses that every page takes from one place."""

import re

import pytest
from markupsafe import Markup

from contracting_hub.models import LintStatus, PublicationStatus
from contracting_hub.web.code import highlighted, style_rules
from contracting_hub.web.labels import (
    attributes,
    count,
    finding_place,
    initials,
    lint_badge,
    lint_summary,
    rating,
    severity_badge,
    status_badge,
)
from contracting_hub.web.render import STATIC_DIR
from contracting_hub.web.session import login_path, safe_next


@pytest.mark.parametrize(
    ("number", "words", "expected"),
    [
        (0, ("star",), "0 stars"),
        (1, ("star",), "1 star"),
        (2, ("star",), "2 stars"),
        (2, ("category", "categories"), "2 categories"),
    ],
)
def test_counts_read_like_sentences(number, words, expected) -> None:
    assert count(number, *words) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Alice Validator", "AV"), ("@bob", "B"), ("a b c", "AB"), ("", "?")],
)
def test_initials_stand_for_a_person(name, expected) -> None:
    assert initials(name) == expected


def test_badges_name_a_state_and_its_tone() -> None:
    assert status_badge(None) == ("Pending", "")
    assert status_badge(PublicationStatus.DRAFT) == ("Draft", "")
    assert status_badge("published") == ("Published", "success")
    assert status_badge(PublicationStatus.DEPRECATED) == ("Deprecated", "warning")
    assert status_badge(PublicationStatus.ARCHIVED) == ("Archived", "warning")
    assert lint_badge(None) == ("Unavailable", "")
    assert lint_badge(LintStatus.PASS) == ("Pass", "success")
    assert lint_badge(LintStatus.WARN) == ("Warn", "warning")
    assert lint_badge(LintStatus.FAIL) == ("Fail", "danger")
    assert severity_badge(" ERROR ") == severity_badge("fatal") == ("Error", "danger")
    assert severity_badge("warn") == severity_badge("warning") == ("Warning", "warning")
    assert severity_badge("note") == ("Info", "")


@pytest.mark.parametrize(
    ("line", "column", "expected"),
    [
        (None, None, "General finding"),
        (0, 3, "General finding"),
        (7, None, "Line 7"),
        (7, 0, "Line 7"),
        (7, 3, "Line 7, Column 3"),
    ],
)
def test_a_finding_names_the_place_the_linter_knows(line, column, expected) -> None:
    assert finding_place(line, column) == expected


@pytest.mark.parametrize(
    ("status", "issues", "expected"),
    [
        (None, 0, "summary status is unavailable"),
        (LintStatus.PASS, 0, "No lint issues"),
        (LintStatus.FAIL, 2, "Blocking lint issues"),
        (LintStatus.WARN, 1, "Non-blocking lint warnings"),
        (LintStatus.PASS, 1, "Review the lint findings"),
    ],
)
def test_the_lint_result_is_explained(status, issues, expected) -> None:
    assert expected in lint_summary(status, issues)


def test_a_rating_needs_somebody_who_rated() -> None:
    assert rating(4.5, 2) == "4.5 avg · 2 ratings"
    assert rating(None, 0) == "No ratings yet"
    assert rating(None, 0, "–") == "–"


def test_attributes_are_escaped_and_only_written_when_given() -> None:
    given = {"id": 'a"b', "required": True, "disabled": False, "rows": 0, "title": None}
    assert attributes(given) == Markup(' id="a&#34;b" required rows="0"')


@pytest.mark.parametrize("source", ["", "\n\nx = 1", 'x = """a\n\nb"""\n', "<b>&amp;</b>\n\n"])
@pytest.mark.parametrize("language", ["python", "diff", "json"])
def test_highlighted_code_reads_exactly_like_the_source(source, language) -> None:
    code = highlighted(source, language)
    text = _plain(code)
    assert text == source.removesuffix("\n")
    assert code.count('class="line"') == text.count("\n") + 1


def _plain(code: Markup) -> str:
    return Markup(re.sub(r"<[^>]+>", "", code)).unescape()


def test_the_style_sheet_holds_the_colours_of_the_highlighter() -> None:
    assert style_rules() in (STATIC_DIR / "hub.css").read_text()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/browse?query=a&sort=b", "/browse?query=a&sort=b"),
        (None, "/"),
        ("browse", "/"),
        ("//evil.test", "/"),
        ("/\\evil.test", "/"),
        ("/login?next=/x", "/"),
        ("/register", "/"),
    ],
)
def test_only_pages_of_this_site_follow_a_sign_in(path, expected) -> None:
    assert safe_next(path) == expected


def test_the_way_to_the_sign_in_remembers_the_page() -> None:
    assert login_path("/") == "/login"
    assert login_path("/browse?a=b", "/register") == "/register?next=%2Fbrowse%3Fa%3Db"
