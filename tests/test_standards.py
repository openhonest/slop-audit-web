"""
The standards page: where the Slop Audit stands against ISO/IEC 5055 and ISO/IEC 42001.

Every word on that page is Adam's, sent 2026-12-08, and every word lives in app/copy.md. So
these tests are about two things and nothing else: that the text is still the text he sent, and
that the one section he left empty stays off the page until somebody writes it.

Data-driven and pure, in the house style. The page is rendered by the real template through the
real route, since a mocked response would test the mock.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.copy import load_copy
from app.main import app

# --- The keys the template reads -------------------------------------------------------------

# Every key standards.html reads, each with a phrase from Adam's text that must survive. The
# phrase is a fingerprint rather than the whole paragraph: a test that pasted all five
# paragraphs back would pass by holding a second copy of the thing it checks.
RENDERED = [
    ("standards.title", "Slop Audit"),
    ("standards.5055.title", "ISO/IEC 5055"),
    ("standards.5055.what", "four characteristics: security, reliability, performance efficiency, and maintainability"),
    ("standards.5055.reliability", "Nobody has shown that the count predicts the behavior in the definition."),
    ("standards.5055.style", "Some of what ISO/IEC 5055 counts is a matter of style."),
    ("standards.5055.roadmap", "It will not cover maintainability."),
    ("standards.5055.suite", "runs the repository's own test suite"),
    ("standards.42001.title", "ISO/IEC 42001"),
    ("standards.42001.body", "The two standards answer different questions."),
    ("standards.footer", "ISO standards"),
]


@pytest.mark.parametrize("key,phrase", RENDERED)
def test_every_key_the_page_reads_exists_and_still_says_what_he_wrote(key, phrase):
    copy = load_copy()
    assert key in copy, f"copy.md is missing {key!r}, so the page would raise rather than render"
    assert phrase in copy[key]


@pytest.mark.parametrize("key,_phrase", RENDERED)
def test_no_section_on_this_page_is_blank(key, _phrase):
    """A blank section renders as an empty paragraph, which reads as a claim nobody made."""
    assert load_copy()[key].strip() != ""


# --- The four claims the page makes about 5055, each stated once -----------------------------


@pytest.mark.parametrize("claim", [
    # The counting is mechanical, and two of the four characteristics have incidents behind them.
    "The counting is mechanical and uses static analysis.",
    "a catalog built from documented incidents, so both have evidence behind them",
])
def test_the_page_credits_5055_where_it_is_evidenced(claim):
    assert claim in load_copy()["standards.5055.what"]


def test_the_page_states_the_reliability_gap_as_an_absence_and_not_as_a_refutation():
    """"Nobody has shown" is the honest form. "Does not predict" would be a claim of our own,
    measured by nobody, which is the exact move this page criticizes."""
    text = load_copy()["standards.5055.reliability"]
    assert "Nobody has shown that the count predicts the behavior in the definition." in text
    assert "does not predict" not in text.lower()


def test_the_audit_claims_no_style_indicator_and_says_objects_can_pass():
    """The strongest sentence Adam sent, and the one most likely to be softened by an editor:
    the audit is not a style checker, and object-oriented code can pass it."""
    text = load_copy()["standards.5055.style"]
    assert "No indicator in it scores style." in text
    assert ("A program built entirely from objects, with no pure functions at all, can pass the "
            "audit if the programmer was rigorous enough.") in text


def test_the_roadmap_names_the_three_it_will_cover_and_the_one_it_will_not():
    text = load_copy()["standards.5055.roadmap"]
    assert "It will cover security, reliability, and performance efficiency." in text
    assert "It will not cover maintainability." in text


# --- The section Adam left empty -------------------------------------------------------------


def test_his_heading_for_the_foundations_position_is_kept_word_for_word():
    """He sent the heading with nothing under it. Keeping the heading in copy.md is how the page
    remembers that a section is owed; throwing it away would lose the only record."""
    assert load_copy()["standards.42001.position.title"] == (
        "The Foundation's position on ISO/IEC 42001")


def test_the_position_itself_is_absent_rather_than_invented():
    """The day this fails, somebody wrote the Foundation's position, and the page renders it."""
    assert "standards.42001.position" not in load_copy()


# --- The rendered page ------------------------------------------------------------------------


def test_the_page_renders_every_paragraph_and_omits_the_heading_with_nothing_under_it():
    client = TestClient(app)
    response = client.get("/standards")
    assert response.status_code == 200
    body = response.text
    for key, phrase in RENDERED:
        assert phrase in body, f"{key} did not reach the page"
    # The empty section's heading must not be on the page while its body does not exist.
    assert "The Foundation's position on ISO/IEC 42001" not in body


def test_the_footer_links_the_standards_page_from_every_page():
    """A page nothing links to is a page nobody reads. The footer is in base.html, so one check
    on the landing page covers the whole site."""
    client = TestClient(app)
    assert '<a href="/standards">' in client.get("/").text


def test_the_page_is_cacheable_because_it_is_the_same_for_everyone():
    """No arm, no result, no reader-specific word on it, so it takes the hour cache the donors
    page takes rather than no-store."""
    client = TestClient(app)
    assert client.get("/standards").headers["cache-control"] == "public, max-age=3600"
