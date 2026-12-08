"""
I/O boundary: clone a public repo and run the static Slop Audit indicators.

Both functions do real I/O (subprocess, filesystem). Neither ever executes the
target repository's code: the analyzer is called with exec_tests=False, so only
the static source and config indicators run (no test suite is executed). That is
what makes pointing this at an arbitrary public repo safe. Failures surface as
AuditError for the route to turn into a message.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from l1_analyzer import indicators

from app.config import AppConfig
from app.logic.guards import size_exceeds
from app.logic.sweep import stale_names

logger = logging.getLogger("slop_audit.services")


class AuditError(Exception):
    """A user-facing failure: bad repo, clone failed, or timeout."""


# --- The donation-notice experiment's counters -------------------------------------------------
#
# WHAT IS STORED, EXHAUSTIVELY. One integer per (UTC day, arm, event). No address, no user agent,
# no repository name, no identifier of any kind, and no row that describes one person's visit.
# The table cannot answer who did anything, because nothing in it is about anybody.
#
# WHY SQLITE ON A DISK AND NOT MEMORY. The test runs for four weeks and the web service restarts
# whenever it deploys, so counters held in a process are counters thrown away. WHY NOT A LOG
# SCRAPE: Render keeps logs for days, not weeks, so a four-week total read from logs would be a
# total of whatever survived.
#
# ABSENCE IS A STATE, NOT A DEFAULT. config["counts_db"] is None when no database is configured,
# and then the experiment is not running at all: no arm is assigned, no notice is rendered, and
# nothing is counted. That is the condition the app ships in today, so a deploy that forgets the
# disk shows every visitor the page they get now rather than half an experiment.

_SCHEMA = """
CREATE TABLE IF NOT EXISTS counts (
  day     TEXT    NOT NULL,
  arm     TEXT    NOT NULL,
  event   TEXT    NOT NULL,
  n       INTEGER NOT NULL,
  PRIMARY KEY (day, arm, event)
) WITHOUT ROWID;
"""


def _connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=5.0)
    # Two uvicorn workers write the same file, so the write-ahead log is what keeps one from
    # locking the other out for the length of a transaction.
    connection.execute("PRAGMA journal_mode=WAL")
    connection.executescript(_SCHEMA)
    return connection


def utc_day(now: datetime | None = None) -> str:
    """The day a count belongs to. UTC, because the page is served to every timezone and a
    local-midnight boundary would move a day's total depending on where the server is."""
    moment = now if now is not None else datetime.now(UTC)
    return moment.date().isoformat()


def count_event(db_path: str, arm: str, event: str, day: str | None = None) -> None:
    """Add one to a counter. Never raises: a results page must not fail because a counter did.
    The caller has already checked that arm and event are known values."""
    try:
        with _connect(db_path) as connection:
            connection.execute(
                "INSERT INTO counts (day, arm, event, n) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(day, arm, event) DO UPDATE SET n = n + 1",
                (day if day is not None else utc_day(), arm, event),
            )
    except sqlite3.Error:
        return


def read_counts(db_path: str) -> list[tuple[str, str, str, int]]:
    """Every counter, as (day, arm, event, count). Raises on a database that cannot be read,
    because a report of nothing would read as a measurement of zero."""
    with _connect(db_path) as connection:
        rows = connection.execute("SELECT day, arm, event, n FROM counts ORDER BY day").fetchall()
    return [(str(d), str(a), str(e), int(n)) for d, a, e, n in rows]


def check_repo_size(slug: str, config: AppConfig) -> None:
    """Fast pre-clone gate via the GitHub API. Raises AuditError if the repo is
    missing/private or over the size cap. If the API can't be reached (network
    down, unauthenticated rate limit), it returns quietly: the clone timeout is
    the real backstop, so an unverifiable size never blocks a legitimate audit."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "slop-audit-web"}
    token = config["github_token"]
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{slug}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise AuditError("Couldn't find that repository. Is it public and spelled correctly?") from error
        return  # 403 rate-limit or other API hiccup: fall through to the clone-timeout backstop.
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return
    size_kb = payload.get("size")
    if isinstance(size_kb, int) and size_exceeds(size_kb, config["max_repo_size_kb"]):
        limit_mb = config["max_repo_size_kb"] // 1024
        raise AuditError(f"That repository is too large to audit here (limit {limit_mb} MB). Try the CLI.")


def clone_repo(clone_url: str, dest: Path, config: AppConfig) -> None:
    """Shallow-clone a public repo into dest. Raises AuditError on failure.
    git clone does not run the repository's hooks on the cloning side, so this
    does not execute repo code."""
    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", "--no-tags", clone_url, str(dest)],
            capture_output=True,
            text=True,
            timeout=config["clone_timeout_seconds"],
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AuditError("That repository took too long to clone.") from error
    except OSError as error:
        raise AuditError("git is not available to clone the repository.") from error
    if result.returncode != 0:
        raise AuditError("Couldn't clone that repository. Is it public and spelled correctly?")


def analyze_source(path: Path, config: AppConfig) -> dict[str, Any]:
    """Parse the source into syntax trees and compute the source indicators
    (mutable state, decision space, type escapes, ...). Never runs the repo's
    tests: exec_tests=False, so only static structure is measured."""
    return dict(
        indicators.compute_source_indicators(
            path, "auto", exec_tests=False, timeout_seconds=config["analyze_timeout_seconds"]
        )
    )


def analyze_config(path: Path) -> dict[str, Any]:
    """Inspect repo hygiene: CI, containerization, pre-commit. Pure file reads."""
    return dict(indicators.compute_config_indicators(path))


def analyze_repo(path: Path, config: AppConfig) -> tuple[str, dict[str, Any]]:
    """Run all static Slop Audit indicators on a cloned repo. Returns
    (language, merged results). Never executes the repo's tests."""
    source = analyze_source(path, config)
    results: dict[str, Any] = {**analyze_config(path), **source}
    lang = str(results.get("lang", "unknown"))
    return lang, results


def sweep_work_dir(work_dir: Path, max_age_seconds: float) -> list[str]:
    """Delete work-dir entries stale_names flags as orphaned: a clone or
    analyze step killed mid-flight (process restart, OOM, a disconnected SSE
    client) whose route-level `finally: rmtree` never ran. Returns the names
    removed, for the caller to log."""
    if not work_dir.exists():
        return []
    now = time.time()
    mtimes = {entry.name: entry.stat().st_mtime for entry in work_dir.iterdir()}
    removed = stale_names(mtimes, max_age_seconds, now)
    for name in removed:
        shutil.rmtree(work_dir / name, ignore_errors=True)
    return removed


def log_audit_event(event: dict[str, Any], config: AppConfig) -> None:
    """Append one JSON line to the permanent audit log. A no-op when
    AUDIT_LOG_DIR isn't set: an ephemeral deploy has nowhere durable to write,
    and writing to a fake default path would look like permanent logging
    while losing everything on the next restart. Never raises: a logging
    failure must not break the audit response a visitor is waiting on."""
    log_dir = config["audit_log_dir"]
    if log_dir is None:
        return
    path = Path(log_dir) / "audit-events.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(json.dumps(event) + "\n")
    except OSError:
        logger.warning("could not write audit log entry", exc_info=True)
