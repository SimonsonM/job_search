"""Daily digest: status stats plus top new matches, written to digests/."""

import logging
import sqlite3
from datetime import date

import config
import db
import filter as filter_mod
import stats as app_stats

logger = logging.getLogger(__name__)


def _age_label(date_posted: str | None) -> str:
    """Human posting age for the digest table.

    Uses filter._parse_date so the label agrees with the recency score -- two
    different parsers for the same field is how a job ends up shown as "today"
    while being scored as a week old.
    """
    posted = filter_mod._parse_date(date_posted)
    if posted is None:
        return "?"
    age = (date.today() - posted).days
    if age < 0:
        return "?"
    if age == 0:
        return "today"
    if age == 1:
        return "1d"
    return f"{age}d"


def _best_band(bands):
    """Highest-responding score band with at least 2 applications.

    Single-application bands are noise, so they are ignored -- otherwise a
    band that happened to get one reply would look like the best channel.
    """
    eligible = [b for b in bands if b[1] >= 2 and b[3] is not None]
    if not eligible:
        return None
    return max(eligible, key=lambda b: b[3])


def run(top_n: int = 10, conn: sqlite3.Connection | None = None) -> None:
    own_conn = conn is None
    if own_conn:
        conn = db.connect()

    status_counts = {
        row["status"]: row["n"]
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
        ).fetchall()
    }
    total = sum(status_counts.values())
    letters_ready = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE cover_letter IS NOT NULL AND status = 'new'"
    ).fetchone()[0]

    funnel = app_stats.funnel(conn)
    # Must be computed before conn.close() below, since the report lines are
    # assembled after the connection is released.
    bands = app_stats.score_bands(conn)

    top = conn.execute(
        """
        SELECT id, title, company, location, salary, url, match_score, date_posted
        FROM jobs
        WHERE status = 'new'
          AND match_score IS NOT NULL
          AND match_score >= ?
        ORDER BY match_score DESC,
                 COALESCE(date_posted, date_found) DESC,
                 date_found DESC
        LIMIT ?
        """,
        (config.COVER_LETTER_MIN_SCORE, top_n),
    ).fetchall()

    prepared = conn.execute(
        """
        SELECT id, title, company, url, match_score
        FROM jobs
        WHERE status = 'prepared'
        ORDER BY match_score DESC,
                 COALESCE(date_posted, date_found) DESC
        LIMIT 10
        """
    ).fetchall()

    followups = conn.execute(
        """
        SELECT id, title, company, date_applied, contact_name,
               CAST(julianday('now') - julianday(date_applied) AS INTEGER) AS days
        FROM jobs
        WHERE status = 'applied'
          AND date_responded IS NULL
          AND date_applied <= date('now', ?)
        ORDER BY date_applied ASC
        """,
        (f"-{config.FOLLOWUP_DAYS} days",),
    ).fetchall()

    if own_conn:
        conn.close()

    today = date.today().isoformat()
    lines = [
        f"# Job search digest — {today}",
        "",
        "## Status",
        f"- Total leads: {total}",
    ]
    for status in sorted(status_counts):
        lines.append(f"- {status}: {status_counts[status]}")
    lines.append(f"- Cover letters ready (new): {letters_ready}")

    n_applied = len(funnel["applied"])
    lines += ["", "## Response rate"]
    if not n_applied:
        lines.append("- Nothing applied to yet.")
    else:
        n_resp = len(funnel["responded"])
        rate = funnel["response_rate"] or 0.0
        lines += [
            f"- Applied: {n_applied}",
            f"- Responded: {n_resp} ({rate:.1f}%)",
            f"- No response: {len(funnel['silent'])} ({100.0 - rate:.1f}%)",
        ]
        if funnel["kinds"]:
            detail = ", ".join(
                f"{kind} {n}" for kind, n in sorted(funnel["kinds"].items())
            )
            lines.append(f"- Breakdown: {detail}")
        if funnel["median_days"] is not None:
            lines.append(
                f"- Median days to response: {funnel['median_days']:.1f}"
            )
        best = _best_band(bands)
        if best:
            label, n, r, band_rate = best
            lines.append(
                f"- Best score band: {label} — {r}/{n} responded"
                f" ({band_rate:.0f}%). Apply there first."
            )
    lines.append("")
    lines.append(f"## Top {len(top)} new matches")
    lines.append("")
    if top:
        lines.append("| Score | Posted | Title | Company | Location | Salary |")
        lines.append("|------:|--------|-------|---------|----------|--------|")
        for row in top:
            lines.append(
                "| {:.0f} | {} | [{}]({}) | {} | {} | {} |".format(
                    row["match_score"],
                    _age_label(row["date_posted"]),
                    (row["title"] or "").replace("|", "\\|"),
                    row["url"],
                    (row["company"] or "?").replace("|", "\\|"),
                    (row["location"] or "?").replace("|", "\\|"),
                    (row["salary"] or "?").replace("|", "\\|"),
                )
            )
    else:
        lines.append("No new matches above the score threshold.")

    if prepared:
        lines += ["", f"## Ready to apply ({len(prepared)} prepared)"]
        lines += [
            "| ID | Score | Title | Company |",
            "|---:|------:|-------|---------|",
        ]
        for row in prepared:
            lines.append(
                f"| {row['id']} | {row['match_score']:.0f}"
                f" | [{row['title']}]({row['url']}) | {row['company'] or '?'} |"
            )
    if followups:
        lines += [
            "",
            f"## Follow-ups suggested (applied {config.FOLLOWUP_DAYS}+ days"
            " ago, no response)",
        ]
        for row in followups:
            who = f" [{row['contact_name']}]" if row["contact_name"] else ""
            lines.append(
                f"- Job {row['id']}: {row['title']} @ {row['company'] or '?'}{who}"
                f" — applied {row['date_applied']} ({row['days']} days ago)"
            )

    config.DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    path = config.DIGEST_DIR / f"{today}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Digest written to {path}")
    print()
    print(f"Top {len(top)} new matches:")
    for row in top:
        print(
            f"  {row['match_score']:>4.0f}  [{_age_label(row['date_posted']):>5}]"
            f"  {row['title']}"
            f" — {row['company'] or '?'} ({row['location'] or '?'})"
        )
        print(f"        {row['url']}")

    if prepared:
        print()
        print(f"Ready to apply ({len(prepared)}):")
        for row in prepared:
            print(
                f"  Job {row['id']:>4}  {row['title']}"
                f" — {row['company'] or '?'}"
            )
    if followups:
        print()
        print(f"Follow-ups suggested ({len(followups)}):")
        for row in followups:
            print(
                f"  Job {row['id']:>4}  {row['title']}"
                f" — applied {row['days']} days ago"
            )

    if n_applied:
        print()
        print(
            f"Response rate: {len(funnel['responded'])}/{n_applied}"
            f" ({funnel['response_rate'] or 0:.1f}%)"
        )
        if funnel["median_days"] is not None:
            print(f"Median days to response: {funnel['median_days']:.1f}")
