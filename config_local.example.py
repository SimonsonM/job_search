# Copy this file to config_local.py and fill in your details.
# config_local.py is gitignored and never committed. Anything set here
# overrides the defaults in config.py.

CANDIDATE_NAME = "Your Full Name"

PROFILE_SUMMARY = """
Your professional summary here. Include:
- Education
- Certifications
- Key technical skills
- Background and target roles
""".strip()

# --- What to search for ------------------------------------------------------
SEARCH_TERMS = [
    "project manager",
    "program manager",
]
JOB_TYPE = None                     # or "contract" / "fulltime"
LOCATION = "United States"
IS_REMOTE = True

# Listings matching this regex score full location points (your state/metro).
HOME_AREA_PATTERN = r"\bohio\b|,\s*oh\b"
# Your timezone's UTC offsets; remote jobs locked to other timezones are dropped.
HOME_UTC_OFFSETS = (-5, -4)         # US Eastern

# --- Pay range that scores full points ----------------------------------------
CORPORATE_HOURLY_MIN = 50
CORPORATE_HOURLY_MAX = 120
CORPORATE_SALARY_MIN = 90_000
CORPORATE_SALARY_MAX = 130_000

# --- Skills: (points, keywords). Points are earned when a description asks for them.
PROFILE_SKILLS = {
    "program": (5.0, ("program management", "stakeholder", "agile", "roadmap")),
    "tools": (5.0, ("jira", "excel", "sql", "power bi")),
}

# --- Requirements you do NOT meet: penalty subtracted when a job asks for them.
DISQUALIFIERS = {
    "active security clearance": 20.0,
    "pmp required": 8.0,
}

# --- Experience the writer must never claim for you.
PROFILE_EXCLUSIONS = [
    "security clearance",
]

# --- Local model used for cover letters, resumes and emails.
OLLAMA_MODEL = "qwen2.5:14b"
