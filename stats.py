"""Application tracking and response-rate analytics.

Two things the pipeline could not do before:

1. Reconstruct the funnel. ``jobs.status`` is overwritten in place, so a job
   that went applied -> interview -> rejected lost every earlier date. Every
   transition now also appends to ``application_events``.
2. Measure anything. There was no ``date_responded`` column, so "how many of my
   applications got a reply" was unanswerable. :func:`report` computes the
   response rate overall and broken down by board, search term and match-score
   band -- the last one being the useful signal, since it shows whether the
   scoring model actually predicts real-world replies and therefore where to
   spend application effort.

Status vocabulary (``STATUS_ORDER``). A "response" is any employer contact,
including a rejection; anything applied to with no ``date_responded`` counts as
no response.
"""

import logging
import sqlite3
from collections import Counter
from datetime import date, datetime

import db

logger = logging.getLogger(__name__)

# Ordered so the funnel reads top to bottom.
STATUS_ORDER = [
    "new",
    "prepared",
    "applied",
    "response",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
]

# Any employer contact, including a rejection. A rejection is still a response
# -- it is data about what got attention, and it ends the follow-up cycle.
RESPONSE_STATUSES = ("response", "interview", "offer", "rejected")

SCORE_BANDS = [
    (90, "90-100"),
    (80, "80-89"),
    (70, "70-79"),
    (60, "60-69"),
    (50, "50-59"),
    (0, "<50"),
]


def _today() -> str:
    return date.today().isoformat()


def _days_between(start: str | None, end: str | None) -> int | None:
    """Whole days from ``start`` to ``end``, or None if either is unparseable."""
    if not start or not end:
        return None
    try:
        a = datetime.fromisoformat(start).date()
        b = datetime.fromisoformat(end).date()
    except ValueError:
        return None
    return (b - a).days


def _median(values: list[int]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2


def band_for(score: float | None) -> str:
    """Bucket a match score into a reporting band."""
    if score is None:
        return "unscored"
    for floor, label in SCORE_BANDS:
        if score >= floor:
            return label
    return "<50"


def _pct(value: float | None) -> str:
    return "  n/a" if value is None else f"{value:5.1f}%"


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
def log_event(
    conn: sqlite3.Connection,
    job_id: int,
    kind: str,
    detail: str | None = None,
    when: str | None = None,
) -> None:
    """Append to the immutable timeline."""
    conn.execute(
        "INSERT INTO application_events (job_id, event_date, kind, detail)"
        " VALUES (?, ?, ?, ?)",
        (job_id, when or _today(), kind, detail),
    )


def set_status(
    conn: sqlite3.Connection,
    job_id: int,
    new_status: str,
    *,
    when: str | None = None,
    detail: str | None = None,
) -> bool:
    """Change a job's status, stamping dates and recording the transition.

    Returns False when no such job exists. ``date_applied`` is stamped on the
    first move into ``applied`` and never overwritten, so re-running a command
    cannot corrupt time-to-response. ``date_responded`` is stamped on the first
    employer contact and likewise preserved.
    """
    row = conn.execute(
        "SELECT status, date_applied, date_responded FROM jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        return False

    today = when or _today()
    updates: list[str] = ["status = ?"]
    params: list = [new_status]

    if new_status == "applied" and not row["date_applied"]:
        updates.append("date_applied = ?")
        params.append(today)

    if new_status in RESPONSE_STATUSES and not row["date_responded"]:
        updates.append("date_responded = ?")
        updates.append("responded_kind = ?")
        params.extend([today, new_status])

    params.append(job_id)
    conn.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE id = ?", params)

    log_event(conn, job_id, new_status, detail, when=today)
    conn.commit()

    if row["status"] != new_status:
        logger.info("Job %d: %s -> %s", job_id, row["status"], new_status)
    return True


def mark_applied(
    conn: sqlite3.Connection, job_ids: list[int], when: str | None = None
) -> list[int]:
    """Mark jobs applied. Returns the ids that actually existed."""
    return [
        job_id
        for job_id in job_ids
        if set_status(conn, job_id, "applied", when=when)
    ]


def set_contact(
    conn: sqlite3.Connection,
    job_id: int,
    name: str | None = None,
    email: str | None = None,
) -> bool:
    """Record the recruiter / hiring manager for a job."""
    sets, params = [], []
    if name is not None:
        sets.append("contact_name = ?")
        params.append(name)
    if email is not None:
        sets.append("contact_email = ?")
        params.append(email)
    if not sets:
        return False
    params.append(job_id)
    cur = conn.execute(
        f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", params
    )
    conn.commit()
    return bool(cur.rowcount)


def timeline(conn: sqlite3.Connection, job_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT event_date, kind, detail FROM application_events"
        " WHERE job_id = ? ORDER BY event_date, id",
        (job_id,),
    ).fetchall()


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
def funnel(conn: sqlite3.Connection) -> dict:
    """Counts per status plus derived response metrics."""
    counts = Counter(
        row["status"] for row in conn.execute("SELECT status FROM jobs")
    )

    applied = conn.execute(
        "SELECT id, title, company, date_applied, date_responded,"
        " responded_kind, match_score, board, search_term"
        " FROM jobs WHERE date_applied IS NOT NULL"
    ).fetchall()

    responded = [r for r in applied if r["date_responded"]]
    silent = [r for r in applied if not r["date_responded"]]

    latencies = [
        d
        for d in (
            _days_between(r["date_applied"], r["date_responded"])
            for r in responded
        )
        if d is not None and d >= 0
    ]

    kinds = Counter(r["responded_kind"] or "response" for r in responded)

    # Oldest unanswered application -- the one most likely to be dead.
    ages = [
        (r, a)
        for r in silent
        for a in (_days_between(r["date_applied"], _today()),)
        if a is not None
    ]
    oldest = max(ages, key=lambda pair: pair[1]) if ages else None

    return {
        "counts": counts,
        "total": sum(counts.values()),
        "applied": applied,
        "responded": responded,
        "silent": silent,
        "response_rate": (
            100.0 * len(responded) / len(applied) if applied else None
        ),
        "kinds": kinds,
        "median_days": _median(latencies),
        "min_days": min(latencies) if latencies else None,
        "max_days": max(latencies) if latencies else None,
        "oldest_silent": oldest,
    }


def breakdown(
    conn: sqlite3.Connection, column: str
) -> list[tuple[str, int, int, float | None]]:
    """``(label, applied, responded, rate)`` grouped by a jobs column.

    ``column`` is internal-only (callers pass literals such as 'board' or
    'search_term'), never user input, which is why it is interpolated.
    """
    rows = conn.execute(
        f"SELECT COALESCE({column}, '(unknown)') AS label,"
        " date_applied, date_responded"
        " FROM jobs WHERE date_applied IS NOT NULL"
    ).fetchall()

    applied, responded = Counter(), Counter()
    for row in rows:
        applied[row["label"]] += 1
        if row["date_responded"]:
            responded[row["label"]] += 1

    out = []
    for label, n in applied.items():
        r = responded.get(label, 0)
        out.append((label, n, r, 100.0 * r / n if n else None))
    # Most applications first, so the biggest channels surface at the top.
    out.sort(key=lambda t: (-t[1], t[0]))
    return out


def score_bands(
    conn: sqlite3.Connection,
) -> list[tuple[str, int, int, float | None]]:
    """Response rate by match-score band."""
    rows = conn.execute(
        "SELECT match_score, date_responded FROM jobs"
        " WHERE date_applied IS NOT NULL"
    ).fetchall()

    applied, responded = Counter(), Counter()
    for row in rows:
        label = band_for(row["match_score"])
        applied[label] += 1
        if row["date_responded"]:
            responded[label] += 1

    out = []
    for label in [l for _, l in SCORE_BANDS] + ["unscored"]:
        n = applied.get(label, 0)
        if not n:
            continue
        r = responded.get(label, 0)
        out.append((label, n, r, 100.0 * r / n if n else None))
    return out


def _section(heading: str, rows) -> None:
    print()
    print(heading)
    print("-" * 52)
    if not rows:
        print("  No applications to break down yet.")
        return
    print(f"  {'label':<28} {'appl':>5} {'resp':>5} {'rate':>7}")
    for label, n, r, rate in rows[:15]:
        print(f"  {str(label)[:28]:<28} {n:>5} {r:>5} {_pct(rate)}")


def report(conn: sqlite3.Connection | None = None) -> None:
    """Print the full application + response-rate report."""
    own = conn is None
    if own:
        conn = db.connect()
        db.init_db(conn)

    f = funnel(conn)
    counts = f["counts"]

    print()
    print("APPLICATION FUNNEL")
    print("-" * 52)
    for status in STATUS_ORDER:
        n = counts.get(status, 0)
        if status == "new" or n:
            print(f"  {status:<12} {n:>5}")
    for status, n in sorted(
        (s, n) for s, n in counts.items() if s not in STATUS_ORDER
    ):
        print(f"  {status:<12} {n:>5}   (unrecognised status)")
    print(f"  {'TOTAL':<12} {f['total']:>5}")

    print()
    print("RESPONSE RATE")
    print("-" * 52)
    n_applied = len(f["applied"])
    if not n_applied:
        print("  Nothing applied to yet, so there is no response rate.")
        print("  Mark applications:  python main.py apply <id> [<id> ...]")
    else:
        n_resp = len(f["responded"])
        rate = f["response_rate"] or 0.0
        print(f"  Applied              {n_applied:>5}")
        print(f"  Got a response       {n_resp:>5}   {_pct(rate)}")
        print(f"  No response          {len(f['silent']):>5}"
              f"   {_pct(100.0 - rate)}")
        if f["kinds"]:
            print()
            for kind in ("interview", "offer", "response", "rejected"):
                n = f["kinds"].get(kind, 0)
                if n:
                    print(f"    {kind:<18} {n:>5}"
                          f"   {_pct(100.0 * n / n_applied)}")

    print()
    print("RESPONSE TIMING")
    print("-" * 52)
    if f["median_days"] is None:
        print("  No responses recorded yet, so there is no timing data.")
    else:
        print(f"  Median days to response   {f['median_days']:.1f}")
        print(f"  Fastest / slowest         {f['min_days']} /"
              f" {f['max_days']} days")
    if f["oldest_silent"]:
        row, age = f["oldest_silent"]
        print(f"  Oldest unanswered         {age} days - job {row['id']}"
              f" {str(row['title'])[:34]} @ {row['company'] or '?'}")

    _section("BY BOARD", breakdown(conn, "board"))
    _section("BY SEARCH TERM", breakdown(conn, "search_term"))
    _section("BY MATCH SCORE", score_bands(conn))

    print()
    print("Note: a rejection counts as a response. Anything applied to with no")
    print("employer contact is counted as no response.")
    print()

    if own:
        conn.close()


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    report()


if __name__ == "__main__":
    run()
