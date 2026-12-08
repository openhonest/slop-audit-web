"""
The donation-notice experiment, as pure functions.

WHAT THE EXPERIMENT IS. Half of the results pages carry a short donation notice below the score
and half carry nothing. Everything else on the page is byte-identical in both arms. The question
is whether the notice earns donations without costing audits.

WHY THE ARM IS A HASH OF THE REPOSITORY SLUG RATHER THAN A COIN TOSS. The app stores nothing
about anybody: no cookies, no sessions, no accounts, no logged addresses. There is therefore no
visitor to keep in one arm, and the only stable identity a result has is the repository it is a
result for. Hashing the slug gives the same arm to the same repository forever, which keeps a
visitor who re-runs one audit in one arm, and keeps the Cloudflare edge cache correct: GET /audit
is cached by ?url=, so a page that varied per request would serve whichever arm was cached first
to everybody for an hour.

WHAT THAT COSTS, STATED RATHER THAN HIDDEN. The arms split evenly over distinct repositories, not
over page views, because popular repositories are audited more than once. The view counts per arm
will therefore not be exactly equal, and the weekly report prints both so the skew is visible
instead of assumed.

WHY sha256 AND NOT hash(). Python's built-in hash() is salted per process, so two web workers
would disagree about which arm a repository is in, and a restart would reassign every repository
in the corpus mid-test. A named digest is the same number on every machine forever.
"""

from __future__ import annotations

import hashlib
from typing import TypedDict

NOTICE = "notice"
QUIET = "quiet"
ARMS = (NOTICE, QUIET)

# view   one results page served, counted at the origin
# click  the donation link clicked, reported by the page itself
# stayed the reader still had the result open after the dwell mark
# repeat the reader ran a second audit from the same page
EVENTS = ("view", "click", "stayed", "repeat")


class ArmSummary(TypedDict):
    arm: str
    views: int
    clicks: int
    stayed: int
    repeats: int
    click_through_pct: float | None
    stayed_pct: float | None
    repeat_pct: float | None


def assign_arm(slug: str) -> str:
    """Which arm this repository's results page is in. Even first digest byte means the notice."""
    digest = hashlib.sha256(slug.encode("utf-8")).digest()
    return NOTICE if digest[0] % 2 == 0 else QUIET


def is_arm(value: str) -> bool:
    return value in ARMS


def is_event(value: str) -> bool:
    return value in EVENTS


def _rate(part: int, whole: int) -> float | None:
    """A rate with no views behind it is not zero, it is unmeasured, so say so with None rather
    than printing 0.0 and inviting somebody to read it as a measurement."""
    if whole <= 0:
        return None
    return round(100.0 * part / whole, 2)


def summarize(rows: list[tuple[str, str, str, int]]) -> list[ArmSummary]:
    """Total each arm over every day. Rows are (day, arm, event, count) in any order."""
    totals: dict[str, dict[str, int]] = {arm: dict.fromkeys(EVENTS, 0) for arm in ARMS}
    for _day, arm, event, count in rows:
        if arm in totals and event in EVENTS:
            totals[arm][event] += count
    out: list[ArmSummary] = []
    for arm in ARMS:
        t = totals[arm]
        out.append({
            "arm": arm,
            "views": t["view"],
            "clicks": t["click"],
            "stayed": t["stayed"],
            "repeats": t["repeat"],
            "click_through_pct": _rate(t["click"], t["view"]),
            "stayed_pct": _rate(t["stayed"], t["view"]),
            "repeat_pct": _rate(t["repeat"], t["view"]),
        })
    return out


def by_day(rows: list[tuple[str, str, str, int]]) -> list[dict[str, object]]:
    """One record per day per arm, oldest first, so a week can be read as a series."""
    grouped: dict[tuple[str, str], dict[str, int]] = {}
    for day, arm, event, count in rows:
        if arm not in ARMS or event not in EVENTS:
            continue
        cell = grouped.setdefault((day, arm), dict.fromkeys(EVENTS, 0))
        cell[event] += count
    records: list[dict[str, object]] = []
    for (day, arm) in sorted(grouped):
        cell = grouped[(day, arm)]
        records.append({
            "day": day, "arm": arm,
            "views": cell["view"], "clicks": cell["click"],
            "stayed": cell["stayed"], "repeats": cell["repeat"],
            "click_through_pct": _rate(cell["click"], cell["view"]),
        })
    return records


def test_is_over(notice_views: int, days_elapsed: int, target_views: int, target_days: int) -> bool:
    """The brief says four weeks or 5,000 notice-arm views, whichever comes later, so both
    conditions must hold. Written as a function because 'whichever comes later' is the opposite
    of the condition a reader reaches for first."""
    return notice_views >= target_views and days_elapsed >= target_days
