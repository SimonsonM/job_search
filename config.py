"""Job search pipeline configuration."""

from pathlib import Path

# Output paths
ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "tracker.db"
DIGEST_DIR = ROOT / "digests"
COVER_LETTER_DIR = ROOT / "cover_letters"
PROFILE_DOCS_DIR = ROOT / "profile_docs"
PROFILE_CONTEXT_PATH = ROOT / "profile_context.txt"
RESUME_DIR = ROOT / "resumes"
EMAIL_DIR = ROOT / "emails"

# Job boards (JobSpy site names)
# ZipRecruiter 403, Glassdoor API blocked — Indeed only for now
JOB_BOARDS = ["indeed"]

# ---------------------------------------------------------------------------
# Remote-only boards (see remote_scraper.py)
#
# These are plain JSON APIs, not scraping: no login, no bot detection, and both
# return the employer's posting date. That last part is the reason they exist
# here at all -- early applicants get disproportionately more replies, and
# Indeed does not reliably expose how old a listing is.
# ---------------------------------------------------------------------------
REMOTE_BOARDS = ["remotive", "himalayas"]

REMOTIVE_API = "https://remotive.com/api/remote-jobs"
HIMALAYAS_API = "https://himalayas.app/jobs/api"

# Himalayas hard-caps limit at 20 per request (verified: asking for 200 returns
# 20) and ignores search/category params, so relevance has to be decided
# client-side while paging the newest-first firehose. 15 pages = 300 recent
# postings, which yields a useful number of matches at the observed hit rate.
HIMALAYAS_PAGE_SIZE = 20
HIMALAYAS_MAX_PAGES = 15

# Politeness delay between API calls. Much lighter than the JobSpy board
# throttle -- these are documented APIs, not scraped HTML.
REMOTE_API_DELAY_MIN = 1.0
REMOTE_API_DELAY_MAX = 2.5

HTTP_TIMEOUT = 30
# Deliberately contains no personal details -- no name, no email, no GitHub
# handle. config.py is tracked in git, so anything identifying belongs in the
# gitignored config_local.py instead.
USER_AGENT = "job-search-pipeline/1.0 (personal use)"

# Example defaults for program / project / operations roles.
# Set your own SEARCH_TERMS (and everything below) in config_local.py.
SEARCH_TERMS = [
    "project manager",
    "program manager",
    "technical program manager",
    "operations manager",
    "business analyst",
]
JOB_TYPE = None   # e.g. "contract" or "fulltime"; Indeed only honours it together with is_remote

# Home area: listings matching this regex score full location points (e.g. r"\bohio\b|,\s*oh\b").
# HOME_UTC_OFFSETS: your timezone(s); remote jobs restricted to other timezones are dropped. Empty = no check.
HOME_AREA_PATTERN = ""
HOME_UTC_OFFSETS = ()

# Location filters (remote listings are covered by IS_REMOTE).
# Defaults below are examples -- override any of these in config_local.py.
LOCATION = "United States"
IS_REMOTE = True

# Rate thresholds
CORPORATE_HOURLY_MIN = 50
CORPORATE_HOURLY_MAX = 120
CORPORATE_SALARY_MIN = 90_000
CORPORATE_SALARY_MAX = 130_000
NONPROFIT_HOURLY_MIN = 40

# Application workflow
FOLLOWUP_DAYS = 7

# ---------------------------------------------------------------------------
# Scoring weights (see filter.py). Sum to exactly 100.
#
# Previously this was title 40 + salary 30 + location 30 and nothing else,
# which meant the description was never read and the posting date was ignored.
# The result was saturation: 15 jobs tied at exactly 100.0, a role posted this
# morning ranked identically to one posted three weeks ago, and roles demanding
# certifications the candidate does not hold topped the list. Two new signals (skills
# from the description, recency from the posting date) plus a disqualifier
# penalty break the ties, so the weights on the original three were trimmed to
# make room rather than letting the total drift past 100.
# ---------------------------------------------------------------------------
TITLE_POINTS = 35.0
SALARY_POINTS = 20.0
LOCATION_POINTS = 20.0
SKILLS_POINTS = 15.0
RECENCY_POINTS = 10.0

# Skill groups matched against the job description. Each group carries the
# points it can contribute; the sum is capped at SKILLS_POINTS so a description
# that merely mentions every buzzword cannot max the section. Ordered by how
# rare the skill is in the market -- rare skills are the differentiators, so they are worth more than "knows Python".
PROFILE_SKILLS = {
    # group name: (points, keywords). Replace with your own skills in config_local.py.
    "program": (
        5.0,
        ("program management", "stakeholder", "agile", "scrum", "roadmap", "cross-functional"),
    ),
    "tools": (
        5.0,
        ("jira", "excel", "sql", "power bi", "confluence"),
    ),
    "domain": (
        5.0,
        ("operations", "process improvement", "vendor management", "budget"),
    ),
}

# Requirements the candidate does NOT have. A job demanding these is a poor fit no
# matter how well the title and salary match, so each subtracts points. This is
# the mirror image of guard.py: the guard stops the generator from *claiming*
# these, this stops the scorer from *recommending* roles that need them.
#
# A description mentioning a term is not proof it is a hard requirement, so the
# penalties are deliberately moderate rather than disqualifying -- except for
# security clearance, which is binary and non-negotiable.
DISQUALIFIERS = {
    # requirement you do NOT meet: penalty. Set your own in config_local.py.
    "active security clearance": 20.0,
    "top secret": 20.0,
    "ts/sci": 20.0,
}

# Seniority gate. Applied to the TITLE only. Roles at director level and above
# normally require prior director/VP experience, which the resume does not show,
# so they are pushed below COVER_LETTER_MIN_SCORE / the digest cutoff regardless
# of how well topic keywords match. Principal/staff are a softer stretch.
SENIORITY_PENALTIES = {
    "director": 55.0,
    "vice president": 55.0,
    "vp": 55.0,
    "svp": 55.0,
    "evp": 55.0,
    "head of": 55.0,
    "chief": 55.0,
    "principal": 15.0,
    "staff": 15.0,
}

# Points by age of posting, newest first. Early applicants get disproportionately
# more replies, which is the entire reason the remote boards are scraped at all.
# A posting older than RECENCY_STALE_DAYS is worse than one of unknown age, so
# verified-stale scores below the unknown floor.
RECENCY_TIERS = (
    (1, 10.0),
    (3, 8.0),
    (7, 6.0),
    (14, 4.0),
    (30, 2.0),
)
RECENCY_UNKNOWN = 3.0
RECENCY_STALE_DAYS = 30

# Candidate profile (personal — see config_local.py)
try:
    from config_local import *  # noqa: F403
except ImportError:
    CANDIDATE_NAME = "Your Name"
    PROFILE_SUMMARY = "Your profile summary here."

# Private skill groups (e.g. product-specific keywords) live in config_local.py
# as PROFILE_SKILLS_EXTRA so they never reach this tracked file.
PROFILE_SKILLS.update(globals().get("PROFILE_SKILLS_EXTRA", {}))

# Throttling (seconds)
# Indeed blocks fast, regular request patterns. 25-60s between search terms
# (~30 min for a full run), a long cooldown after any failure, and an abort
# after repeated failures so a block is never hammered.
RATE_LIMIT_MIN = 25
RATE_LIMIT_MAX = 60
FAILURE_COOLDOWN = 180        # seconds to wait after a failed scrape
MAX_CONSECUTIVE_FAILURES = 3  # abort the run after this many in a row
COVER_LETTER_DELAY_MIN = 15
COVER_LETTER_DELAY_MAX = 45

# Ollama (local, OpenAI-compatible)
OLLAMA_BASE_URL = "http://localhost:11434/v1"
OLLAMA_MODEL = "qwen2.5:14b"
COVER_LETTER_MIN_SCORE = 50
