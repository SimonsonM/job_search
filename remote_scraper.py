"""Remote-only job boards: Remotive and Himalayas.

Why this exists alongside ``scraper.py``
----------------------------------------
``scraper.py`` uses JobSpy against Indeed (ZipRecruiter 403s, Glassdoor is
blocked). Indeed is noisy, skews on-site, and does not reliably expose how old a
listing is. These two boards are remote-only, publish their data as plain JSON
APIs with no login and no bot detection, and -- crucially -- return the
employer's *posting date*.

That last field is the point. Early applicants get disproportionately more
replies, so ``date_posted`` is stored and the digest ranks fresh postings first.
Applying to a job 3 days old beats applying to one that is 3 weeks old and has
already filled its interview slate.

Board quirks (all verified against the live APIs, not assumed)
-------------------------------------------------------------
Remotive
    Verified 2026-10-01: the public API ignores ``search``, ``limit``,
    ``offset`` AND ``category`` -- every combination returns the same fixed
    16 jobs. It is a stub, not a search endpoint. So it is called once, and
    ``search_term`` is derived from each job's own content rather than from a
    query that the API never honoured.
    ``candidate_required_location`` is a freeform string ("USA", "Worldwide",
    "Europe", "Northern America, LATAM, Europe, APAC").
    ``salary`` is a display string like ``"$90k - $105k"``.

Himalayas
    Ignores ``search``, ``q``, ``query`` AND ``category`` -- every one returns
    the same firehose. So relevance must be decided client-side. It also caps
    ``limit`` at 20 (asking for 200 returns 20), hence offset paging.
    The firehose is sorted newest-first, which suits the freshness goal.
    ``pubDate`` is a Unix timestamp, not ISO.
    ``minSalary``/``maxSalary`` are meaningless without ``salaryPeriod``, which
    is one of annual/hourly/monthly -- 50.12-83.54 "hourly" is a real salary,
    1000-1000 "monthly" is not an annual figure.
    ``locationRestrictions`` (["India"], ["United States"]) and
    ``timezoneRestrictions`` (UTC offsets) give precise eligibility filtering
    that most boards do not offer at all.
"""

import html
import logging
import random
import re
import sqlite3
import time
from datetime import datetime, timezone

import requests

import config
import db

logger = logging.getLogger(__name__)

INSERT_SQL = """
    INSERT OR IGNORE INTO jobs
        (title, company, location, url, board, salary, description,
         search_term, date_posted)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# Wisconsin is US Central: UTC-6 standard, UTC-5 daylight. A job restricted to
# timezones that include neither cannot be worked from here.
CENTRAL_UTC_OFFSETS = (-6, -5)

# Substrings that mean "a US-based candidate is eligible".
US_LOCATION_HINTS = (
    "usa",
    "u.s.",
    "us,",
    "united states",
    "north america",
    "northern america",
    "worldwide",
    "anywhere",
    "global",
    "remote - worldwide",
    "americas",
)

# Himalayas spells eligibility as country names. An empty list means worldwide.
US_COUNTRY_NAMES = ("united states", "usa", "u.s.", "united states of america")

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _throttle() -> None:
    """Short polite pause between API calls."""
    time.sleep(random.uniform(config.REMOTE_API_DELAY_MIN,
                              config.REMOTE_API_DELAY_MAX))


def _get(url: str, params: dict | None = None) -> dict | None:
    """GET JSON, tolerating transient failures.

    Returns None rather than raising: one board being down must not abort the
    whole run, and a rate-limit response should not look like a crash.
    """
    try:
        resp = requests.get(
            url,
            params=params,
            headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
            timeout=config.HTTP_TIMEOUT,
        )
    except requests.RequestException:
        logger.warning("Request failed for %s", url)
        return None

    if resp.status_code == 429:
        logger.warning("Rate limited by %s - backing off", url)
        time.sleep(20)
        return None
    if resp.status_code != 200:
        logger.warning("HTTP %d from %s", resp.status_code, url)
        return None

    try:
        return resp.json()
    except ValueError:
        logger.warning("Non-JSON response from %s", url)
        return None


def _strip_html(text: str | None) -> str | None:
    """Flatten HTML job descriptions to plain text.

    Remotive descriptions are HTML and run to ~36KB. They are fed to the LLM for
    cover-letter generation, so tags and entities are stripped to keep the
    prompt budget on actual content.
    """
    if not text:
        return None
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text).strip()
    return text or None


def _iso_date(value) -> str | None:
    """Normalise an ISO-8601 string or Unix timestamp to YYYY-MM-DD."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    # "2026-09-21T12:55:11" -- the date part is all that matters here.
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    if text.isdigit():
        return _iso_date(int(text))
    return None


# ---------------------------------------------------------------------------
# Salary normalisation
# ---------------------------------------------------------------------------
# filter._parse_amounts() decides hourly vs yearly from words in the string, and
# falls back to "hourly" whenever the biggest number is under 1000. So a Remotive
# salary of "$90k - $105k" left as-is would be read as $105/hour -- a fabricated
# match against the $125-150/hr requirement. Amounts are therefore expanded to
# full numbers and labelled with an explicit period before they are stored.
_NUM_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|m)?(?![a-z])", re.IGNORECASE)
_HOUR_RE = re.compile(r"\b(hour(ly)?|hrs?|hrly)\b|/\s*h\b")
_MONTH_RE = re.compile(r"\bmonth(ly)?\b|/\s*mo\b")


def _expand_amounts(text: str) -> list[float]:
    """Pull numbers out of a display string, expanding k/m suffixes."""
    amounts = []
    for raw, suffix in _NUM_RE.findall(text):
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        if suffix:
            value *= 1_000_000 if suffix.lower() == "m" else 1_000
        amounts.append(value)
    return amounts


def _format_salary(low: float, high: float, period: str) -> str:
    """Render a salary in the form filter._parse_amounts() reads correctly.

    Monthly figures are converted to annual so they are compared on the same
    basis as every other listing.
    """
    if period == "monthly":
        low, high, period = low * 12, high * 12, "yearly"
    label = "hourly" if period == "hourly" else "yearly"

    def fmt(n: float) -> str:
        return f"{n:g}" if n < 1000 else f"{n:,.0f}"

    if low == high:
        return f"{fmt(low)} {label}"
    return f"{fmt(low)}-{fmt(high)} {label}"


def normalize_salary_text(text: str | None) -> str | None:
    """Normalise a freeform salary string (Remotive style)."""
    if not text or not text.strip():
        return None

    lowered = text.lower()
    amounts = _expand_amounts(lowered)
    if not amounts:
        return None

    if _HOUR_RE.search(lowered):
        period = "hourly"
    elif _MONTH_RE.search(lowered):
        period = "monthly"
    else:
        period = "yearly"

    low, high = min(amounts), max(amounts)

    # A bare figure under 1000 with no period word is almost certainly hourly
    # ("$95/hr" written as just "95"); an annual salary that low is not a match
    # for these requirements anyway.
    if period == "yearly" and high < 1000:
        period = "hourly"

    return _format_salary(low, high, period)


def himalayas_salary(job: dict) -> str | None:
    """Build a salary string from Himalayas' structured fields.

    Returns None when the currency is present and not USD. Storing a EUR figure
    as if it were USD would inflate the score -- EUR 74k reads as a $74k US
    salary and clears thresholds it should not. Omitting it scores 0, which is
    the honest outcome.
    """
    low, high = job.get("minSalary"), job.get("maxSalary")
    if low is None and high is None:
        return None

    currency = (job.get("currency") or "").strip().upper()
    if currency and currency != "USD":
        return None

    try:
        low = float(low) if low is not None else float(high)
        high = float(high) if high is not None else float(low)
    except (TypeError, ValueError):
        return None

    period = (job.get("salaryPeriod") or "").strip().lower()
    if period in ("hour", "hourly"):
        period = "hourly"
    elif period in ("month", "monthly"):
        period = "monthly"
    else:
        period = "yearly"

    return _format_salary(min(low, high), max(low, high), period)


# ---------------------------------------------------------------------------
# Eligibility: can this job actually be worked from Wisconsin?
# ---------------------------------------------------------------------------
def _allows_us_freeform(location: str | None) -> bool:
    """Remotive-style freeform location string."""
    if not location or not location.strip():
        # No stated restriction -- treat as open rather than discard it.
        return True
    lowered = location.lower()
    return any(
        re.search(r"(?<![a-z])" + re.escape(hint) + r"(?![a-z])", lowered)
        for hint in US_LOCATION_HINTS
    )


def himalayas_allows_us(job: dict) -> bool:
    """Himalayas structured country + timezone restrictions.

    An empty ``locationRestrictions`` means worldwide, which is eligible.
    ``timezoneRestrictions`` is checked only when populated: it lists UTC
    offsets the employer will accept, and Central time (-6/-5) must be among
    them. This catches "US-only" jobs that are really East- or West-Coast-only.
    """
    countries = job.get("locationRestrictions") or []
    if countries:
        names = [str(c).strip().lower() for c in countries]
        if not any(n in US_COUNTRY_NAMES for n in names):
            return False

    offsets = job.get("timezoneRestrictions") or []
    if offsets:
        try:
            numeric = {float(o) for o in offsets}
        except (TypeError, ValueError):
            return True
        if not numeric.intersection(CENTRAL_UTC_OFFSETS):
            return False

    return True


# ---------------------------------------------------------------------------
# Client-side relevance (Himalayas ignores search params)
# ---------------------------------------------------------------------------
# Each entry maps regex patterns to the config.SEARCH_TERMS entry they stand
# for, so a Himalayas row still gets honest first-touch attribution in the
# response-rate breakdown instead of a blank search_term.
KEYWORD_TERMS = [
    ("AI engineer", (
        r"\bai\b", r"artificial intelligence", r"\bllms?\b", r"machine learning",
        r"\bmlops\b", r"generative ai", r"\brag\b", r"agentic", r"deep learning",
        r"\bnlp\b", r"ai/ml",
    )),
    ("AI infrastructure engineer", (
        r"platform engineer", r"infrastructure engineer", r"\bsre\b", r"devops",
        r"site reliability", r"cloud engineer",
    )),
    ("technical program manager", (
        r"program manager", r"project manager", r"delivery manager", r"\btpm\b",
        r"scrum master", r"technical account manager",
    )),
    ("privacy engineer", (
        r"privacy", r"\bhipaa\b", r"compliance", r"governance", r"\bgrc\b",
        r"\bsoc ?2\b", r"\bgdpr\b", r"risk analyst",
    )),
    ("security engineer", (
        r"security", r"cyber", r"infosec", r"appsec", r"penetration test",
        r"\bosint\b", r"vulnerability",
    )),
    ("data engineer", (
        r"data engineer", r"data analyst", r"data science", r"\banalytics\b",
        r"power bi", r"\betl\b", r"business intelligence",
    )),
    ("knowledge graph engineer", (
        r"knowledge graph", r"ontolog", r"\brdf\b", r"sparql", r"semantic web",
    )),
    ("AI consultant", (
        r"solutions engineer", r"forward deployed", r"implementation consultant",
        r"solutions architect", r"ai consultant",
    )),
]

# Roles that would otherwise match a keyword but are not targets. Himalayas'
# firehose is full of these ("Ads Quality Rater", "Content Reviewer", clinical
# and sales roles), and they waste both the digest and cover-letter budget.
TITLE_EXCLUDE = re.compile(
    r"content reviewer|quality rater|ads quality|search evaluator|"
    r"customer (service|support|success)|call center|telemarketing|"
    r"\bsales\b|account executive|business development|"
    r"\bnurse\b|clinical|physician|pharmacist|therapist|"
    r"marketing (manager|specialist|coordinator)|social media|"
    r"copywriter|graphic design|video editor|interpreter|translator|"
    r"bookkeeper|executive assistant|administrative assistant|"
    r"warehouse|forklift|driver|dental|veterinar",
    re.IGNORECASE,
)


def _match_term(text: str) -> str | None:
    """Return the config.SEARCH_TERMS entry this text best matches."""
    if not text:
        return None
    for term, patterns in KEYWORD_TERMS:
        for pattern in patterns:
            if re.search(pattern, text, re.IGNORECASE):
                return term
    return None


def _remote_location(detail: str | None) -> str:
    """Build a location string that scores as remote.

    filter.score_location() awards LOCATION_POINTS only when it sees a remote
    or Wisconsin keyword. These boards are remote-only by definition but report
    eligibility as "USA" or nothing at all, which would score 0 and quietly cost
    every remote job a fifth of its score. Prefixing "Remote" makes the fact
    explicit and keeps the eligibility detail visible.
    """
    detail = (detail or "").strip()
    return f"Remote ({detail})" if detail else "Remote (Worldwide)"


def save_jobs(
    conn: sqlite3.Connection, rows: list[tuple], board: str
) -> tuple[int, int]:
    """Insert normalised rows; return (inserted, skipped).

    ``INSERT OR IGNORE`` on the unique url means a job already stored from
    another board keeps its original attribution.
    """
    inserted = 0
    skipped = 0
    for row in rows:
        try:
            cur = conn.execute(INSERT_SQL, row)
        except sqlite3.Error:
            logger.exception("Insert failed for %s row", board)
            skipped += 1
            continue
        if cur.rowcount:
            inserted += 1
        else:
            skipped += 1
    conn.commit()
    return inserted, skipped


def fetch_remotive(conn: sqlite3.Connection) -> tuple[int, int]:
    """Fetch Remotive's single fixed listing set.

    The API ignores every query parameter (see module docstring), so this makes
    ONE call. The previous version looped all 41 search terms, which fetched the
    same 16 jobs 41 times and -- worse -- stamped each row with the term being
    looped rather than anything the API had matched. That is fabricated
    attribution: it would have populated the response-rate "BY SEARCH TERM"
    breakdown with a term the board never actually matched on. The term is now
    derived from the job's own title/tags/category, the same way Himalayas rows
    are attributed.
    """
    data = _get(config.REMOTIVE_API)
    if not data:
        return 0, 0

    jobs = data.get("jobs") or []
    logger.info("Remotive -> %d listings (API ignores search/limit/offset)",
                len(jobs))

    rows: list[tuple] = []
    seen: set[str] = set()

    for job in jobs:
        url = (job.get("url") or "").strip()
        title = (job.get("title") or "").strip()
        if not url or not title or url in seen:
            continue
        seen.add(url)

        if TITLE_EXCLUDE.search(title):
            continue
        if not _allows_us_freeform(job.get("candidate_required_location")):
            continue

        tags = " ".join(job.get("tags") or [])
        haystack = f"{title} {tags} {job.get('category') or ''}"
        term = _match_term(haystack)
        if not term:
            continue

        rows.append((
            title,
            (job.get("company_name") or "").strip() or None,
            _remote_location(job.get("candidate_required_location")),
            url,
            "remotive",
            normalize_salary_text(job.get("salary")),
            _strip_html(job.get("description")),
            term,
            _iso_date(job.get("publication_date")),
        ))

    logger.info("Remotive: %d of %d listings are relevant and US-eligible",
                len(rows), len(jobs))
    if not rows:
        return 0, 0
    return save_jobs(conn, rows, "remotive")


def fetch_himalayas(conn: sqlite3.Connection) -> tuple[int, int]:
    """Page Himalayas' newest-first firehose and filter client-side.

    The API ignores search/category params and caps limit at 20, so this walks
    ``offset`` and keeps only rows that are US-eligible and relevant. Newest
    first is exactly what the freshness ranking wants.
    """
    rows: list[tuple] = []
    seen: set[str] = set()
    scanned = 0

    for page in range(config.HIMALAYAS_MAX_PAGES):
        if page > 0:
            _throttle()

        data = _get(config.HIMALAYAS_API, {
            "limit": config.HIMALAYAS_PAGE_SIZE,
            "offset": page * config.HIMALAYAS_PAGE_SIZE,
        })
        if not data:
            break

        jobs = data.get("jobs") or []
        if not jobs:
            break
        scanned += len(jobs)

        for job in jobs:
            url = (job.get("applicationLink") or "").strip()
            title = (job.get("title") or "").strip()
            if not url or not title or url in seen:
                continue
            seen.add(url)

            if TITLE_EXCLUDE.search(title):
                continue
            if not himalayas_allows_us(job):
                continue

            categories = " ".join(
                (job.get("categories") or []) + (job.get("parentCategories") or [])
            )
            term = _match_term(f"{title} {categories}")
            if not term:
                continue

            countries = ", ".join(job.get("locationRestrictions") or [])
            rows.append((
                title,
                (job.get("companyName") or "").strip() or None,
                _remote_location(countries),
                url,
                "himalayas",
                himalayas_salary(job),
                _strip_html(job.get("description")),
                term,
                _iso_date(job.get("pubDate")),
            ))

        # Fewer than a full page means the firehose is exhausted.
        if len(jobs) < config.HIMALAYAS_PAGE_SIZE:
            break

    logger.info("Himalayas: scanned %d recent postings, %d relevant",
                scanned, len(rows))
    if not rows:
        return 0, 0
    return save_jobs(conn, rows, "himalayas")


FETCHERS = {
    "remotive": fetch_remotive,
    "himalayas": fetch_himalayas,
}


def run() -> int:
    """Pull every configured remote board. Returns total new jobs stored."""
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

    for board in config.REMOTE_BOARDS:
        fetcher = FETCHERS.get(board)
        if fetcher is None:
            logger.warning("No fetcher for remote board %r", board)
            continue
        try:
            inserted, skipped = fetcher(conn)
        except Exception:
            logger.exception("Remote board %r failed", board)
            continue
        logger.info("%s: %d new, %d skipped", board, inserted, skipped)
        total_inserted += inserted
        total_skipped += skipped

    conn.close()
    logger.info(
        "Remote boards done. %d new jobs stored, %d skipped (duplicate or"
        " ineligible). DB: %s",
        total_inserted, total_skipped, config.DB_PATH,
    )
    return total_inserted


if __name__ == "__main__":
    run()
