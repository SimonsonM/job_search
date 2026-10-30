"""Scrape job boards via JobSpy and store leads in tracker.db."""

import logging
import random
import sqlite3
import time
from math import isnan

import pandas as pd
from jobspy import scrape_jobs

import config
import db

logger = logging.getLogger(__name__)

RESULTS_WANTED = 50
INSERT_SQL = """
    INSERT OR IGNORE INTO jobs
        (title, company, location, url, board, salary, description, search_term)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def _is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and isnan(value):
        return True
    return pd.isna(value)


def _text(value) -> str | None:
    if _is_missing(value):
        return None
    text = str(value).strip()
    return text or None


def _format_salary(row) -> str | None:
    minimum = row.get("min_amount")
    maximum = row.get("max_amount")
    interval = _text(row.get("interval"))
    if _is_missing(minimum) and _is_missing(maximum):
        return None
    if not _is_missing(minimum) and not _is_missing(maximum):
        amount = f"{minimum:g}-{maximum:g}"
    elif not _is_missing(minimum):
        amount = f"{minimum:g}+"
    else:
        amount = f"up to {maximum:g}"
    return f"{amount} {interval}".strip() if interval else amount


def _throttle() -> None:
    """Sleep between search terms to avoid getting blocked by job boards."""
    seconds = random.uniform(config.RATE_LIMIT_MIN, config.RATE_LIMIT_MAX)
    logger.info("Throttling %.1fs before next search term", seconds)
    time.sleep(seconds)


def save_jobs(
    conn: sqlite3.Connection, df: pd.DataFrame, search_term: str | None = None
) -> tuple[int, int]:
    """Insert rows; return (inserted, skipped).

    ``search_term`` records which query surfaced the job. Because the insert is
    ``OR IGNORE`` on the unique url, a job found by several queries keeps the
    first one -- first-touch attribution, which is what the response-rate
    breakdown in ``stats`` reports against.
    """
    inserted = 0
    skipped = 0

    for _, row in df.iterrows():
        title = _text(row.get("title"))
        url = _text(row.get("job_url"))
        if not title or not url:
            skipped += 1
            continue

        cur = conn.execute(
            INSERT_SQL,
            (
                title,
                _text(row.get("company")),
                _text(row.get("location")),
                url,
                _text(row.get("site")),
                _format_salary(row),
                _text(row.get("description")),
                search_term,
            ),
        )
        if cur.rowcount:
            inserted += 1
        else:
            skipped += 1

    conn.commit()
    return inserted, skipped


def scrape_term(conn: sqlite3.Connection, search_term: str) -> tuple[int, int]:
    logger.info("Scraping: %r", search_term)
    try:
        df = scrape_jobs(
            site_name=config.JOB_BOARDS,
            search_term=search_term,
            location=config.LOCATION,
            is_remote=config.IS_REMOTE,
            **({"job_type": config.JOB_TYPE} if getattr(config, "JOB_TYPE", None) else {}),
            results_wanted=RESULTS_WANTED,
            country_indeed="USA",
            verbose=0,
        )
    except Exception:
        logger.exception("Scrape failed for %r", search_term)
        return -1, -1

    if df is None or df.empty:
        logger.info("No results for %r", search_term)
        return 0, 0

    logger.info("Fetched %d rows for %r", len(df), search_term)
    return save_jobs(conn, df, search_term=search_term)


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect()
    db.init_db(conn)

    total_inserted = 0
    total_skipped = 0

    failures = 0
    for i, term in enumerate(config.SEARCH_TERMS):
        if i > 0:
            _throttle()
        inserted, skipped = scrape_term(conn, term)
        if inserted < 0:
            failures += 1
            if failures >= config.MAX_CONSECUTIVE_FAILURES:
                logger.error(
                    "%d scrapes failed in a row - likely rate-limited or "
                    "blocked. Aborting; retry later.", failures)
                break
            logger.warning("Cooling down %ds after failure", config.FAILURE_COOLDOWN)
            time.sleep(config.FAILURE_COOLDOWN)
            continue
        failures = 0
        total_inserted += inserted
        total_skipped += skipped

    conn.close()
    logger.info(
        "Done. %d new jobs stored, %d skipped (duplicate or invalid). DB: %s",
        total_inserted,
        total_skipped,
        config.DB_PATH,
    )


if __name__ == "__main__":
    run()
