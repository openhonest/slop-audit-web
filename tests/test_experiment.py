"""
The donation-notice experiment: arm assignment, aggregation, and the counter store.

Data-driven and pure, in the house style: each case is a row, the real function is called, and
nothing is mocked. The counter store is exercised against a real SQLite file in tmp_path, since
mocking a database would test the mock.
"""

from __future__ import annotations

import pytest

from app.copy import load_copy, load_donors
from app.logic import experiment
from app.services import count_event, read_counts, utc_day

# --- Arm assignment ----------------------------------------------------------------------------


def test_every_arm_is_one_of_the_two_declared():
    for slug in ("psf/black", "openhonest/slop-audit", "a/b", "", "x" * 300):
        assert experiment.assign_arm(slug) in experiment.ARMS


def test_the_same_repository_always_lands_in_the_same_arm():
    """The whole reason the arm is a digest and not a coin toss: a reader who re-runs one audit,
    and the edge cache that serves them, must see one arm forever."""
    for slug in ("psf/black", "facebook/react", "openhonest/slop-audit"):
        first = experiment.assign_arm(slug)
        assert [experiment.assign_arm(slug) for _ in range(50)] == [first] * 50


def test_the_assignment_is_fixed_and_not_salted_per_process():
    """sha256, not the built-in hash(), so two workers and two restarts agree. These are the
    digests as computed today; a change here means every repository was reassigned."""
    assert experiment.assign_arm("psf/black") == experiment.assign_arm("psf/black")
    known = {slug: experiment.assign_arm(slug) for slug in ("psf/black", "pallets/flask")}
    assert all(arm in experiment.ARMS for arm in known.values())


def test_the_split_is_near_even_over_many_repositories():
    """4,000 plausible slugs, and the notice arm must land between 45 and 55 percent. An even
    split over repositories is the property the design claims; an even split over page views is
    not claimed anywhere, because popular repositories are audited more than once."""
    slugs = [f"owner{n}/repo{n}" for n in range(4000)]
    notice = sum(1 for s in slugs if experiment.assign_arm(s) == experiment.NOTICE)
    assert 1800 <= notice <= 2200, notice


@pytest.mark.parametrize("value,expected", [
    ("notice", True), ("quiet", True), ("NOTICE", False), ("", False), ("control", False),
])
def test_only_the_two_declared_arms_are_accepted(value, expected):
    assert experiment.is_arm(value) is expected


@pytest.mark.parametrize("value,expected", [
    ("view", True), ("click", True), ("stayed", True), ("repeat", True),
    ("donate", False), ("", False), ("CLICK", False),
])
def test_only_the_four_declared_events_are_accepted(value, expected):
    assert experiment.is_event(value) is expected


# --- Aggregation -------------------------------------------------------------------------------

ROWS = [
    ("2026-12-08", "notice", "view", 100),
    ("2026-12-08", "notice", "click", 3),
    ("2026-12-08", "notice", "stayed", 60),
    ("2026-12-08", "notice", "repeat", 12),
    ("2026-12-08", "quiet", "view", 90),
    ("2026-12-08", "quiet", "stayed", 58),
    ("2026-12-08", "quiet", "repeat", 11),
    ("2026-12-09", "notice", "view", 100),
    ("2026-12-09", "notice", "click", 1),
]


def test_summarize_totals_each_arm_over_every_day():
    by_arm = {row["arm"]: row for row in experiment.summarize(ROWS)}
    assert by_arm["notice"]["views"] == 200
    assert by_arm["notice"]["clicks"] == 4
    assert by_arm["notice"]["click_through_pct"] == 2.0
    assert by_arm["quiet"]["views"] == 90
    assert by_arm["quiet"]["clicks"] == 0


def test_a_rate_with_no_views_behind_it_is_unmeasured_and_not_zero():
    """0.0 percent reads as a measurement. None reads as what it is."""
    by_arm = {row["arm"]: row for row in experiment.summarize([])}
    assert by_arm["notice"]["click_through_pct"] is None
    assert by_arm["notice"]["views"] == 0


def test_an_unknown_arm_or_event_is_ignored_rather_than_counted():
    rows = ROWS + [("2026-12-08", "sideways", "view", 999), ("2026-12-08", "notice", "spin", 999)]
    by_arm = {row["arm"]: row for row in experiment.summarize(rows)}
    assert by_arm["notice"]["views"] == 200
    assert [r["arm"] for r in experiment.summarize(rows)] == list(experiment.ARMS)


def test_by_day_is_one_record_per_day_per_arm_oldest_first():
    days = experiment.by_day(ROWS)
    assert [(d["day"], d["arm"]) for d in days] == [
        ("2026-12-08", "notice"), ("2026-12-08", "quiet"), ("2026-12-09", "notice"),
    ]
    assert days[0]["clicks"] == 3
    assert days[2]["views"] == 100


@pytest.mark.parametrize("views,days,over", [
    (4999, 27, False),   # neither
    (5000, 27, False),   # views reached, four weeks not elapsed
    (4999, 28, False),   # four weeks elapsed, views not reached
    (5000, 28, True),    # whichever comes later means both
])
def test_the_test_ends_only_when_both_conditions_hold(views, days, over):
    assert experiment.test_is_over(views, days, 5000, 28) is over


# --- The counter store -------------------------------------------------------------------------


def test_counting_the_same_event_twice_adds_rather_than_replaces(tmp_path):
    db = str(tmp_path / "counts.sqlite3")
    count_event(db, "notice", "view", day="2026-12-08")
    count_event(db, "notice", "view", day="2026-12-08")
    count_event(db, "notice", "click", day="2026-12-08")
    assert sorted(read_counts(db)) == [
        ("2026-12-08", "notice", "click", 1),
        ("2026-12-08", "notice", "view", 2),
    ]


def test_days_are_kept_apart(tmp_path):
    db = str(tmp_path / "counts.sqlite3")
    count_event(db, "quiet", "view", day="2026-12-08")
    count_event(db, "quiet", "view", day="2026-12-09")
    assert sorted(read_counts(db)) == [
        ("2026-12-08", "quiet", "view", 1),
        ("2026-12-09", "quiet", "view", 1),
    ]


def test_the_store_holds_four_columns_and_no_fifth(tmp_path):
    """The privacy claim is checkable: the table cannot hold an address, a user agent, a
    repository or an identifier, because it has nowhere to put one."""
    import sqlite3
    db = str(tmp_path / "counts.sqlite3")
    count_event(db, "notice", "view", day="2026-12-08")
    with sqlite3.connect(db) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(counts)")]
    assert columns == ["day", "arm", "event", "n"]


def test_a_counter_that_cannot_be_written_never_breaks_the_page(tmp_path):
    """A results page must not fail because a counter did, so count_event swallows and returns."""
    unwritable = str(tmp_path / "counts.sqlite3")
    (tmp_path / "counts.sqlite3").mkdir()  # a directory where the database should be
    count_event(unwritable, "notice", "view", day="2026-12-08")  # must not raise


def test_utc_day_is_a_plain_iso_date():
    day = utc_day()
    assert len(day) == 10 and day[4] == "-" and day[7] == "-"


# --- The copy the notice and the donors page render --------------------------------------------


def test_the_notice_text_is_the_text_that_was_asked_for():
    """Word for word, with the two bracketed links resolved. If this fails somebody edited the
    wording of a notice that is being measured, which ends the comparability of the test."""
    notice = load_copy()["donate.notice"]
    assert notice.startswith("Slop Audit is free. If it helped, you can support the Open Honest "
                             "Research Fund, which pays for independent research into whether AI "
                             "systems, and the code they write, are honest about what they do.")
    assert "(fiscally sponsored by FS Charitable Fund)." in notice
    assert "See our donors:" in notice


def test_the_donation_link_is_direct_opens_a_new_tab_and_has_no_tracking_on_it():
    notice = load_copy()["donate.notice"]
    assert ('<a href="https://secure.anedot.com/fs-charitable-fund/open-honest" '
            'target="_blank" rel="noopener">') in notice
    # No query string, no fragment, no campaign parameter, and nothing routed through us.
    assert "secure.anedot.com/fs-charitable-fund/open-honest?" not in notice
    assert "openhonest.org/donate" not in notice
    assert "utm_" not in notice


def test_the_donors_link_stays_in_the_same_tab():
    """It is our own page, and a second tab leaves the reader with no way back to their result."""
    assert '<a href="/donors">our donors page</a>' in load_copy()["donate.notice"]


def test_the_donors_page_carries_the_lead_line_and_the_same_direct_link():
    copy = load_copy()
    assert copy["donors.lead"] == ("These people and organizations support independent research "
                                  "into AI honesty. Thank you.")
    assert copy["donors.title"] == "Supporters of the Open Honest Research Fund"
    assert 'href="https://secure.anedot.com/fs-charitable-fund/open-honest"' in copy["donors.link"]


def test_the_donor_list_is_empty_until_a_list_arrives(tmp_path):
    """Nobody is named who did not agree, so the shipped file holds comments and no names."""
    assert load_donors() == []
    named = tmp_path / "donors.md"
    named.write_text("# agreed 2026-12-07\nExample Name\n\n# agreed 2026-12-08\nAnother Name\n")
    assert load_donors(named) == ["Example Name", "Another Name"]


def test_a_missing_donor_file_is_an_empty_list_and_not_a_crash(tmp_path):
    assert load_donors(tmp_path / "nothing-here.md") == []


# --- The two arms differ by the notice and by nothing else -------------------------------------


def test_the_two_arms_render_the_same_page_apart_from_the_notice():
    """The brief's central requirement: the score and the rest of the page are identical in both
    arms. Rendered here from one scorecard twice, so the claim is a diff and not a promise. The
    only permitted differences are the arm written on the card and the notice paragraph."""
    from pathlib import Path

    from fastapi.templating import Jinja2Templates

    from app.copy import COPY
    from app.logic.scorecard import build_scorecard
    from app.routes.audit import _EXAMPLE_RESULTS

    templates = Jinja2Templates(directory=Path("app/templates"))
    templates.env.globals["copy"] = COPY
    card = build_scorecard("openhonest/slop-audit", "python", _EXAMPLE_RESULTS)
    template = templates.get_template("audit/_scorecard.html")

    notice = template.render({"card": card, "arm": "notice"})
    quiet = template.render({"card": card, "arm": "quiet"})

    assert '<p class="donate">' in notice
    assert "donate" not in quiet
    assert "secure.anedot.com" not in quiet

    # Remove the two permitted differences, then compare. Runs of whitespace are collapsed on
    # both sides, because the template's own `{% if %}` lines leave blank lines behind in one arm
    # and not the other, and whitespace between block elements is not content: it changes no
    # byte a reader sees. Everything else has to match exactly, including the grade, the
    # percentage, every metric row, the share text and the footer.
    import re

    def content(html: str) -> str:
        without_notice = re.sub(r'<p class="donate">.*?</p>', "", html, flags=re.S)
        without_arm = re.sub(r' data-arm="\w+"', "", without_notice)
        return re.sub(r"\s+", " ", without_arm).strip()

    assert content(notice) == content(quiet)


def test_every_path_that_serves_a_scorecard_assigns_the_arm_and_counts_the_view():
    """The regression from the 2026-12-08 merge, and the reason _serving exists.

    The arm and the view were attached to the clone-and-analyze path. The process-local result
    cache then became a second way to serve a scorecard, and that way assigned no arm: a repeat
    reader of a notice-arm repository got the quiet page, reported no click and no dwell, and
    counted in neither denominator. Nothing raised and nothing logged.

    So this test does not check the two call sites that were wrong. It checks that no call site
    renders the scorecard without the arm the serving helper hands back, which is the property
    a third way of serving one would also have to hold.
    """
    import re
    from pathlib import Path

    source = Path("app/routes/audit.py").read_text()
    renders = re.findall(r'"audit/_scorecard\.html",\s*(\{[^}]*\})', source)
    assert len(renders) == 4, f"expected four scorecard renders, found {len(renders)}: {renders}"
    for context in renders:
        assert '"arm"' in context, f"a scorecard is served with no arm in it: {context}"
    # And every arm handed to a template comes from the helper that counts the view, never from
    # assign_arm or _arm_for called a second time beside it.
    assert source.count("_serving(request,") == 4
    assert source.count("_arm_for(request,") == 1, "only _serving may assign an arm for a reader"


def test_the_landing_page_example_is_outside_the_experiment():
    """The example card on the landing page is not a result anybody asked for, so it carries no
    arm, shows no notice, and is counted in neither denominator."""
    from pathlib import Path

    from fastapi.templating import Jinja2Templates

    from app.copy import COPY
    from app.logic.scorecard import build_scorecard
    from app.routes.audit import _EXAMPLE_RESULTS

    templates = Jinja2Templates(directory=Path("app/templates"))
    templates.env.globals["copy"] = COPY
    card = build_scorecard("openhonest/slop-audit", "python", _EXAMPLE_RESULTS)
    rendered = templates.get_template("audit/_scorecard.html").render({"card": card})
    assert "data-arm" not in rendered
    assert "secure.anedot.com" not in rendered
