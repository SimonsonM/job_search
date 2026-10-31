"""Score jobs in tracker.db against profile settings in config.

Five additive signals plus a subtractive one:

    title     35   does the role name match a target role
    salary    20   does the pay clear the corporate/nonprofit threshold
    location  20   remote, home area, or hybrid
    skills    15   does the description ask for what the candidate actually has
    recency   10   how fresh is the posting
    penalty   -N   does it require credentials you do not hold

The last three were added because the original three alone saturated: 15 jobs
tied at exactly 100.0, so the ranking could not tell a role posted this morning
that matches your rarest skills from a three-week-old posting demanding
certifications you do not hold. Both are real failure modes -- an unrankable top of list means
application effort gets spent in arbitrary order, and early applicants get
disproportionately more replies.
"""

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime

import config
import db
import guard

logger = logging.getLogger(__name__)

REMOTE_KEYWORDS = ("remote", "work from home", "wfh", "anywhere", "telecommute")
HYBRID_KEYWORDS = ("hybrid",)


@dataclass
class JobScores:
    title: float
    salary: float
    location: float
    skills: float = 0.0
    recency: float = 0.0
    penalty: float = 0.0
    #: Which disqualifiers were found -- surfaced in the digest so a low score
    #: is explainable rather than mysterious.
    flags: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        raw = (
            self.title
            + self.salary
            + self.location
            + self.skills
            + self.recency
            - self.penalty
        )
        # Penalties are allowed to drag a job to the floor but never below it,
        # and the additive signals are weighted to sum to exactly 100.
        return round(max(0.0, min(raw, 100.0)), 1)


def score_title(title: str | None) -> float:
    """Up to TITLE_POINTS for match to config.SEARCH_TERMS (target roles)."""
    if not title:
        return 0.0

    cap = config.TITLE_POINTS
    text = title.lower()
    best = 0.0
    for term in config.SEARCH_TERMS:
        phrase = term.lower()
        if phrase in text:
            return cap  # full phrase match

        # Partial credit only for multi-word terms with 2+ relevant word
        # hits. A single overlapping word ("engineer", "manager") is far
        # too weak a signal on its own and caused false positives.
        # All words must appear (any order); that is a weaker signal than the
        # exact phrase, so it earns 60% rather than a full match. Previously
        # 2-of-N hits earned full credit and "Platform Data Engineer" tied
        # "AI platform engineer".
        words = [w for w in phrase.split() if len(w) > 2]
        if len(words) < 2:
            continue
        if all(guard.term_in(text, word) for word in words):
            best = max(best, cap * 0.6)

    return min(best, cap)


def _parse_amounts(salary: str) -> tuple[list[float], str | None]:
    """Return numeric amounts and pay period hint (hourly/yearly)."""
    text = salary.lower()
    period = None
    if any(k in text for k in ("hour", "/hr", "hrly")):
        period = "hourly"
    elif any(k in text for k in ("year", "yr", "annual", "salary")):
        period = "yearly"

    amounts = [float(m.replace(",", "")) for m in re.findall(r"[\d,]+(?:\.\d+)?", text)]
    if not amounts:
        return [], period

    # Bare large numbers without a period hint are treated as annual.
    if period is None and max(amounts) >= 1000:
        period = "yearly"
    if period is None and max(amounts) < 1000:
        period = "hourly"

    return amounts, period


def score_salary(salary: str | None) -> float:
    """Up to SALARY_POINTS for meeting corporate or nonprofit thresholds."""
    if not salary:
        return 0.0

    amounts, period = _parse_amounts(salary)
    if not amounts:
        return 0.0

    cap = config.SALARY_POINTS
    low, high = min(amounts), max(amounts)

    if period == "hourly":
        if low >= config.CORPORATE_HOURLY_MIN and high <= config.CORPORATE_HOURLY_MAX:
            return cap
        if low >= config.CORPORATE_HOURLY_MIN:
            return cap * 0.8
        if low >= config.NONPROFIT_HOURLY_MIN:
            return cap * 0.6
        if high >= config.NONPROFIT_HOURLY_MIN * 0.9:
            return cap * 0.33
        return 0.0

    # Yearly (or assumed annual)
    corp_min, corp_max = config.CORPORATE_SALARY_MIN, config.CORPORATE_SALARY_MAX
    if high >= corp_min and low <= corp_max:
        return cap
    if low >= corp_min:
        return cap * 0.8
    if high >= corp_min * 0.9:
        return cap * 0.4
    return 0.0


def score_location(location: str | None) -> float:
    """Up to LOCATION_POINTS for remote, your home area (HOME_AREA_PATTERN), or hybrid."""
    if not location:
        return 0.0

    cap = config.LOCATION_POINTS
    text = location.lower()
    if any(k in text for k in REMOTE_KEYWORDS):
        return cap
    home = getattr(config, "HOME_AREA_PATTERN", "")
    if home and re.search(home, text):
        return cap
    if any(k in text for k in HYBRID_KEYWORDS):
        return cap * 2 / 3

    return 0.0


def score_skills(description: str | None) -> float:
    """Up to SKILLS_POINTS for skills the profile genuinely has.

    Each group in ``config.PROFILE_SKILLS`` contributes its own points once any
    of its keywords appear, and the total is capped. Awarding per-group rather
    than per-hit is deliberate: a description repeating "Python" nine times
    should not outscore one that mentions Merkle proofs once, because the rare
    skill is the actual differentiator.
    """
    if not description:
        return 0.0

    text = description.lower()
    earned = 0.0
    for group_points, keywords in config.PROFILE_SKILLS.values():
        if any(guard.term_in(text, k) for k in keywords):
            earned += group_points

    return min(earned, config.SKILLS_POINTS)


def _parse_date(value: str | None) -> date | None:
    """Parse an ISO-ish posting date, tolerating a time component or Z suffix."""
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    for parser in (datetime.fromisoformat,):
        try:
            parsed = parser(text)
        except ValueError:
            continue
        # A tz-aware timestamp is converted rather than truncated, so a posting
        # at 23:00 UTC yesterday is not counted as today.
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed.date()
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def score_recency(date_posted: str | None, today: date | None = None) -> float:
    """Up to RECENCY_POINTS for a fresh posting.

    Unknown age gets ``RECENCY_UNKNOWN`` rather than zero. Indeed does not
    reliably expose a posting date, so treating missing data as "old" would
    penalise every Indeed row for a gap in the source rather than for the job
    being stale. A *verified* stale posting scores below that neutral floor.
    """
    posted = _parse_date(date_posted)
    if posted is None:
        return config.RECENCY_UNKNOWN

    today = today or date.today()
    age = (today - posted).days

    # A posting dated in the future is bad source data, not a great lead.
    if age < 0:
        return config.RECENCY_UNKNOWN

    for max_age, points in config.RECENCY_TIERS:
        if age <= max_age:
            return points

    return 0.0


def find_disqualifiers(description: str | None) -> tuple[float, list[str]]:
    """Return (total penalty, matched terms) for credentials the candidate lacks."""
    if not description:
        return 0.0, []

    text = description.lower()
    penalty = 0.0
    flags = []
    for term, points in config.DISQUALIFIERS.items():
        if guard.term_in(text, term):
            penalty += points
            flags.append(term)

    return penalty, flags


def find_seniority_penalty(title: str | None) -> tuple[float, list[str]]:
    """Return (penalty, matched terms) for titles above the profile's level."""
    if not title:
        return 0.0, []

    text = title.lower()
    worst = 0.0
    flags: list[str] = []
    for term, points in config.SENIORITY_PENALTIES.items():
        if guard.term_in(text, term):
            flags.append(f"level:{term}")
            worst = max(worst, points)  # worst tier wins, no stacking

    return worst, flags


def score_job(
    title: str | None,
    salary: str | None,
    location: str | None,
    description: str | None = None,
    date_posted: str | None = None,
    today: date | None = None,
) -> JobScores:
    penalty, flags = find_disqualifiers(description)
    level_penalty, level_flags = find_seniority_penalty(title)
    penalty += level_penalty
    flags = flags + level_flags
    return JobScores(
        title=score_title(title),
        salary=score_salary(salary),
        location=score_location(location),
        skills=score_skills(description),
        recency=score_recency(date_posted, today=today),
        penalty=penalty,
        flags=flags,
    )


def connect(db_path: str | None = None) -> sqlite3.Connection:
    return db.connect(db_path)


def update_scores(conn: sqlite3.Connection | None = None) -> int:
    """Score every job and write match_score. Returns number of rows updated.

    Recency is scored against a single ``today`` snapshot rather than calling
    ``date.today()`` per row, so a run that straddles midnight cannot leave two
    jobs posted on the same day with different scores.
    """
    own_conn = conn is None
    if own_conn:
        conn = connect()

    today = date.today()
    rows = conn.execute(
        "SELECT id, title, salary, location, description, date_posted FROM jobs"
    ).fetchall()
    updated = 0
    for row in rows:
        scores = score_job(
            row["title"],
            row["salary"],
            row["location"],
            row["description"],
            row["date_posted"],
            today=today,
        )
        conn.execute(
            "UPDATE jobs SET match_score = ? WHERE id = ?",
            (scores.total, row["id"]),
        )
        updated += 1

    conn.commit()
    if own_conn:
        conn.close()

    logger.info("Updated match_score for %d jobs", updated)
    return updated


def get_top_jobs(
    n: int,
    min_score: float,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """Return up to N jobs with match_score >= min_score, best first.

    Ties are broken by posting date, then by when the job was first seen.
    ``COALESCE`` is used rather than ``NULLS LAST`` so the ordering is correct
    on any SQLite version -- a NULL posting date falls back to the discovery
    date instead of sorting unpredictably.
    """
    own_conn = conn is None
    if own_conn:
        conn = connect()

    rows = conn.execute(
        """
        SELECT * FROM jobs
        WHERE match_score IS NOT NULL AND match_score >= ?
        ORDER BY match_score DESC,
                 COALESCE(date_posted, date_found) DESC,
                 date_found DESC
        LIMIT ?
        """,
        (min_score, n),
    ).fetchall()

    if own_conn:
        conn.close()

    return [dict(row) for row in rows]


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    update_scores()
    top = get_top_jobs(10, min_score=50)
    logger.info("%d jobs scored >= 50 (showing up to 10)", len(top))
    for job in top:
        flags = ""
        penalty, matched = find_disqualifiers(job.get("description"))
        if matched:
            flags = f"  [needs: {', '.join(matched)}]"
        logger.info(
            "  %.1f  %s @ %s  (posted %s)%s",
            job["match_score"],
            job["title"],
            job["company"] or "?",
            job.get("date_posted") or "?",
            flags,
        )


if __name__ == "__main__":
    run()
