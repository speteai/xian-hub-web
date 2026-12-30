"""Highlight source code without a script in the browser."""

from __future__ import annotations

from markupsafe import Markup
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import DiffLexer, JsonLexer, PythonLexer

# Contract sources are shown exactly as published, blank lines at the edges included.
_EXACT = {"stripnl": False, "ensurenl": False}
_LEXERS = {
    "python": PythonLexer(**_EXACT),
    "diff": DiffLexer(**_EXACT),
    "json": JsonLexer(**_EXACT),
}
_FORMATTER = HtmlFormatter(nowrap=True, style="one-dark")


def highlighted(source: str, language: str) -> Markup:
    """Return one element per line. The style sheet numbers them, so copies contain only code."""
    lines = highlight(source, _LEXERS[language], _FORMATTER).removesuffix("\n").split("\n")
    return Markup("\n".join(f'<span class="line">{line}</span>' for line in lines))


def style_rules() -> str:
    """Return the colours of the style sheet; run this after changing the Pygments style."""
    rules = _FORMATTER.get_style_defs(".hub-code").splitlines()
    return "\n".join(rule for rule in rules if rule.startswith(".hub-code ."))
