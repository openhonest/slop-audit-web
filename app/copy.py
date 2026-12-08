"""
Single editable source for all user-facing card copy: copy.md.

Edit copy.md to change the wording. Each `## key` section becomes one string,
with newlines collapsed to spaces. `{braces}` are fill-ins the code supplies; a
section with no braces is returned verbatim. A requested key that is missing
fails loud rather than rendering a blank, per "a silent failure is a lie".
"""

from __future__ import annotations

import re
from pathlib import Path

_COPY_PATH = Path(__file__).parent / "copy.md"
_DONORS_PATH = Path(__file__).parent / "donors.md"
# Markdown links in copy.md render as real links: [text](url) -> <a>.
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _anchor(text: str, href: str) -> str:
    """A link to another site opens in a new tab. A link inside this site does not, because
    sending a reader to our own donors page in a second tab leaves them with two tabs and no
    obvious way back to the result they were reading."""
    if href.startswith(("/", "#")):
        return f'<a href="{href}">{text}</a>'
    return f'<a href="{href}" target="_blank" rel="noopener">{text}</a>'


def _render_inline(paragraph: str) -> str:
    collapsed = re.sub(r"\s+", " ", paragraph).strip()
    return _LINK.sub(lambda match: _anchor(match.group(1), match.group(2)), collapsed)


def load_copy(path: Path = _COPY_PATH) -> dict[str, str]:
    """Parse copy.md into {key: paragraph}. `## key` starts a section; a top-level
    `# ` heading (a divider) ends the current section without starting one."""
    sections: dict[str, list[str]] = {}
    key: str | None = None
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            key = line[3:].strip()
            sections[key] = []
        elif line.startswith("# "):
            key = None
        elif key is not None:
            sections[key].append(line)
    return {k: _render_inline(" ".join(lines)) for k, lines in sections.items()}


def load_donors(path: Path = _DONORS_PATH) -> list[str]:
    """The names on the donors page, in file order.

    ONE NAME PER LINE, AND NOBODY IS ADDED FROM ANYWHERE ELSE. The list is what Adam sends and
    nothing else: not a payment processor's export, not a thank-you email, not a commit history.
    A name appears here only because a donor agreed to be named, and this file is the record of
    that agreement. Lines starting with `#` are comments and blank lines are ignored, so the
    file can carry the date each agreement arrived without printing it.

    An empty list is a real state and the page says so in words. It is never padded.
    """
    if not path.is_file():
        return []
    names = []
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            names.append(stripped)
    return names


COPY = load_copy()


def text(key: str, **fields: str) -> str:
    if key not in COPY:
        raise KeyError(f"copy.md is missing section: {key!r}")
    value = COPY[key]
    return value.format(**fields) if fields else value
