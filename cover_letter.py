"""Generate cover letters for high-scoring jobs via local Ollama (two-pass)."""

import logging
import random
import re
import sqlite3
import time
from pathlib import Path

import config
import db
import guard
import llm
import profile_builder

logger = logging.getLogger(__name__)

# Both system prompts carry guard.exclusion_prompt(). Without it a model
# tailoring a letter to, say, a SCADA/ICS or SOC job description will echo that
# job's own vocabulary back as the candidate's history -- which is exactly how
# one letter ended up claiming SCADA experience the candidate does not have.
DRAFT_SYSTEM = """You write concise first-person cover letters for job applications.
Use the candidate profile. Be specific to the role. About 200–250 words, three short paragraphs.
Ground every claim in the supplied profile or background documents.
Output only the letter text—no preamble, labels, or markdown fences."""

REWRITE_SYSTEM = """You rewrite cover letters so they sound like a real person wrote them.
Keep first person. Be specific and direct. Preserve factual claims from the draft.
Do NOT add any new factual claims about experience, employers, tools, or certifications
that the draft does not already make.
Do NOT use corporate buzzwords or filler openings like "I am writing to express my interest"
or "I am excited to apply." Output only the rewritten letter—no commentary."""


def connect(db_path: str | None = None) -> sqlite3.Connection:
    return db.connect(db_path)


def pending_jobs(
    conn: sqlite3.Connection,
    limit: int | None = None,
) -> list[dict]:
    query = """
        SELECT id, title, company, location, salary, board, url,
               match_score, description
        FROM jobs
        WHERE cover_letter IS NULL
          AND status = 'new'
          AND match_score IS NOT NULL
          AND match_score >= ?
        ORDER BY match_score DESC
        """
    params: list = [config.COVER_LETTER_MIN_SCORE]
    if limit:
        query += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def _delay() -> None:
    seconds = random.uniform(
        config.COVER_LETTER_DELAY_MIN,
        config.COVER_LETTER_DELAY_MAX,
    )
    logger.info("Waiting %.1fs before next request", seconds)
    time.sleep(seconds)


def _chat(messages: list[dict]) -> str:
    return llm.chat(messages)


def _job_context(job: dict) -> str:
    company = job.get("company") or "the company"
    location = job.get("location") or "not specified"
    salary = job.get("salary") or "not specified"
    description = (job.get("description") or "").strip()
    if len(description) > 1500:
        description = description[:1500] + " ..."

    lines = [
        f"Candidate: {config.CANDIDATE_NAME}",
        "Profile:",
        config.PROFILE_SUMMARY,
        "",
        "Role:",
        f"- Title: {job['title']}",
        f"- Company: {company}",
        f"- Location: {location}",
        f"- Compensation: {salary}",
    ]
    if description:
        lines += ["", "Job description excerpt:", description]
    background = profile_builder.load_context()
    if background:
        lines += ["", "Candidate background documents:", background]
    return "\n".join(lines)


def _draft_prompt(job: dict) -> str:
    return f"""Write a concise first-person cover letter for this role.

{_job_context(job)}

Close with a brief sign-off using the candidate's name."""


def _rewrite_prompt(draft: str, job: dict) -> str:
    company = job.get("company") or "the company"
    return f"""Rewrite this cover letter for the {job["title"]} role at {company}.
Make it sound natural and human—specific, direct, no buzzwords, no generic openings.

Draft:
{draft}"""


def generate_letter(
    job: dict,
    *,
    delay_before: bool = True,
    fast: bool = False,
) -> str | None:
    """Two-pass: draft, then humanize. Delays are skipped when fast=True.

    Returns ``None`` when the fabrication guard rejects the output. Callers
    must treat ``None`` as "do not save, do not show".
    """
    if delay_before and not fast:
        _delay()

    constraints = guard.exclusion_prompt()

    draft = _chat(
        [
            {"role": "system", "content": DRAFT_SYSTEM + constraints},
            {"role": "user", "content": _draft_prompt(job)},
        ]
    )
    logger.info("Draft complete for job %d (%d chars)", job["id"], len(draft))

    blocked, _ = guard.scan(draft)
    if blocked:
        logger.error(
            "Draft for job %d BLOCKED (claimed: %s) - not rewriting",
            job["id"],
            ", ".join(blocked),
        )
        return None

    if not fast:
        _delay()
    final = _chat(
        [
            {"role": "system", "content": REWRITE_SYSTEM + constraints},
            {"role": "user", "content": _rewrite_prompt(draft, job)},
        ]
    )
    logger.info("Rewrite complete for job %d (%d chars)", job["id"], len(final))

    letter, _, _ = guard.check(final, f"Cover letter for job {job['id']}")
    return letter


def _slug(value: str | None) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return slug[:50] or "unknown"


def export_letter(job: dict, text: str) -> Path:
    """Write the letter to cover_letters/ with the apply link at the top."""
    config.COVER_LETTER_DIR.mkdir(parents=True, exist_ok=True)
    score = job.get("match_score") or 0
    filename = f"{score:03.0f}_{_slug(job.get('company'))}_{_slug(job['title'])}.md"
    path = config.COVER_LETTER_DIR / filename
    header = (
        f"# Cover letter — {job['title']}"
        + (f" @ {job.get('company')}" if job.get("company") else "")
        + "\n\n"
        f"- Match score: {score:.0f}\n"
        f"- Location: {job.get('location') or 'not specified'}\n"
        f"- Salary: {job.get('salary') or 'not specified'}\n"
        f"- Board: {job.get('board') or '?'}\n"
        f"- Apply: {job.get('url') or '?'}\n"
        f"- Job ID: {job['id']}\n\n---\n\n"
    )
    path.write_text(header + text + "\n", encoding="utf-8")
    return path


def save_letter(conn: sqlite3.Connection, job_id: int, text: str) -> None:
    conn.execute(
        "UPDATE jobs SET cover_letter = ? WHERE id = ?",
        (text, job_id),
    )
    conn.commit()


def generate_all(
    conn: sqlite3.Connection | None = None,
    limit: int | None = None,
    fast: bool = False,
) -> int:
    """Generate cover letters for eligible jobs. Returns count written."""
    own_conn = conn is None
    if own_conn:
        conn = connect()

    jobs = pending_jobs(conn, limit=limit)
    written = 0
    blocked = 0

    for i, job in enumerate(jobs):
        logger.info(
            "Job %d/%d — %s @ %s",
            i + 1,
            len(jobs),
            job["title"],
            job.get("company") or "?",
        )
        try:
            letter = generate_letter(job, delay_before=i > 0, fast=fast)
        except RuntimeError:
            logger.exception("Failed job %d", job["id"])
            continue

        if letter is None:
            # Guard rejected it. Leave cover_letter NULL so it is not saved,
            # exported, or copied anywhere.
            blocked += 1
            logger.error(
                "Job %d skipped - fabricated claim blocked. Review the posting "
                "manually before applying.",
                job["id"],
            )
            continue

        save_letter(conn, job["id"], letter)
        path = export_letter(job, letter)
        written += 1
        logger.info("Saved cover letter for job %d -> %s", job["id"], path)

    if own_conn:
        conn.close()

    logger.info("Wrote %d cover letter(s)", written)
    if blocked:
        logger.warning("%d cover letter(s) BLOCKED by the fabrication guard", blocked)
    return written


def run(limit: int | None = None, fast: bool = False) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    generate_all(limit=limit, fast=fast)


if __name__ == "__main__":
    run()
