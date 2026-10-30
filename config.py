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

# Search terms aligned with the ACTUAL resume (see config_local.py).
# Retuned 2026-10-01: the previous list was built against a stale profile
# summary describing a "cybersecurity analyst / construction PM" and missed the
# strongest matches entirely -- privacy/compliance
# engineering, RAG/LLM platform work, knowledge graphs and forward-deployed AI.
SEARCH_TERMS = [
    # --- Contract / consulting first (fast income) ---
    "IT consultant",
    "cybersecurity consultant",
    "AI consultant",
    "technical consultant",
    "OSINT analyst",
    "security analyst",
    "cybersecurity analyst",
    "threat modeling",
    "GRC analyst",
    "HIPAA compliance",
    "compliance analyst",
    "data analyst",
    "business analyst",
    "Power BI developer",
    "operations analyst",
    # --- Project / program management (construction, energy, IT, AI) ---
    "project manager",
    "technical project manager",
    "IT project manager",
    "construction project manager",
    "project manager energy",
    "technical program manager",
    "AI project manager",
    "program manager",
    "scrum master",
    "operations manager",
    "regional manager",
    "facility operations manager",
    "hydroelectric",
    # --- AI / platform engineering ---
    "AI operations",
    "AI engineer",
    "AI platform engineer",
    "LLM engineer",
    "RAG engineer",
    "MLOps engineer",
    "forward deployed engineer",
    "AI solutions architect",
    "AI implementation",
    # --- Security / privacy engineering ---
    "security engineer",
    "application security engineer",
    "privacy engineer",
    "compliance engineer",
    "knowledge graph engineer",
]
JOB_TYPE = "contract"   # Indeed: only honoured together with is_remote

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
    "knowledge_graph": (
        4.0,
        (
            "knowledge graph", "ontology", "rdf", "sparql", "owl",
            "semantic web", "rdfs",
        ),
    ),
    "ai_platform": (
        4.0,
        (
            "llm", "rag", "retrieval augmented", "vector search", "vector database",
            "chromadb", "mcp", "model context protocol", "multi-agent",
            "agentic", "embedding", "prompt engineering", "fine-tuning",
            "langchain", "inference",
        ),
    ),
    "compliance": (
        4.0,
        (
            "hipaa", "gdpr", "soc 2", "rbac", "threat model", "phi",
            "data subject", "access control", "audit log", "privacy by design",
            "governance",
        ),
    ),
    "mlops": (
        3.0,
        ("mlops", "mlflow", "azure ml", "azure machine learning",
         "model registry", "responsible ai", "power bi", "fabric"),
    ),
    "engineering": (
        3.0,
        ("python", "fastapi", "pytest", "sqlite", "rest api", "async",
         "postgresql", "docker", "linux"),
    ),
    "security_ops": (
        3.0,
        ("osint", "penetration test", "red team", "endpoint", "malware",
         "threat model", "security assessment", "risk assessment"),
    ),
    "domain": (
        3.0,
        ("hydroelectric", "hydro", "power generation", "utility", "energy",
         "construction", "faa", "aviation", "manufacturing", "facility"),
    ),
    "program": (
        2.0,
        ("program management", "technical program", "stakeholder", "scrum",
         "agile", "roadmap", "vendor management", "cross-functional"),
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
    "active security clearance": 20.0,
    "top secret": 20.0,
    "ts/sci": 20.0,
    "secret clearance": 20.0,
    "cissp": 12.0,
    "scada": 12.0,
    "industrial control system": 10.0,
    "ics/ot": 10.0,
    "cism": 8.0,
    "certified ethical hacker": 8.0,
    "oscp": 8.0,
    "splunk": 5.0,
    "siem": 5.0,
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
