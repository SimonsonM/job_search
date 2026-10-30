"""One-command application packet: tailored resume + cover letter + recruiter
email, cover letter copied to the clipboard, and the application page opened
in the browser. You paste, click submit, then `python main.py apply <id>`."""

import logging
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import config
import cover_letter
import db
import guard
import llm
import profile_builder

logger = logging.getLogger(__name__)

RESUME_SYSTEM = """You tailor the candidate's resume for one specific job opening.
Use ONLY facts from the provided background documents — never invent employers,
titles, dates, certifications, or skills. You may reorder, trim, and rephrase to
emphasize what matters for this role. Never add experience the documents do not
contain, even when the job description asks for it. Output clean markdown with sections:
Summary, Skills, Experience, Education, Certifications. No commentary."""

EMAIL_SYSTEM = """You write short, direct recruiter outreach emails for job
applications. First person, 80-120 words, no buzzwords, no generic openings.
Reference one specific fact from the candidate's background that fits this role.
Only reference facts that appear in the supplied background — never invent any.
Output exactly this format:

Subject: <subject line>

<email body>

Sign off with the candidate's name. No commentary."""

CLIPBOARD_TOOLS = (
    ("wl-copy",),
    ("xclip", "-selection", "clipboard"),
    ("xsel", "--clipboard", "--input"),
)


def _slug(value: str | None) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return slug[:50] or "unknown"


def get_job(conn: sqlite3.Connection, job_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def _job_block(job: dict) -> str:
    description = (job.get("description") or "").strip()
    if len(description) > 1500:
        description = description[:1500] + " ..."
    lines = [
        f"- Title: {job['title']}",
        f"- Company: {job.get('company') or 'the company'}",
        f"- Location: {job.get('location') or 'not specified'}",
        f"- Compensation: {job.get('salary') or 'not specified'}",
    ]
    if description:
        lines += ["", "Job description excerpt:", description]
    return "\n".join(lines)


def _background() -> str:
    """Fresh profile docs if present, else cached context, else profile summary."""
    context = profile_builder.build_context()
    if context:
        return context
    return profile_builder.load_context() or config.PROFILE_SUMMARY


def generate_tailored_resume(job: dict, background: str) -> Path | None:
    config.RESUME_DIR.mkdir(parents=True, exist_ok=True)
    try:
        content = llm.chat(
            [
                {"role": "system", "content": RESUME_SYSTEM + guard.exclusion_prompt()},
                {
                    "role": "user",
                    "content": (
                        f"Job opening:\n{_job_block(job)}\n\n"
                        f"Candidate background documents:\n{background}"
                    ),
                },
            ]
        )
    except RuntimeError:
        logger.exception("Resume generation failed for job %d", job["id"])
        return None

    content, _, _ = guard.check(content, f"Tailored resume for job {job['id']}")
    if content is None:
        return None

    path = config.RESUME_DIR / f"{job['id']:04d}_{_slug(job.get('company'))}_resume.md"
    path.write_text(content + "\n", encoding="utf-8")
    return path


def generate_recruiter_email(job: dict, background: str) -> Path | None:
    config.EMAIL_DIR.mkdir(parents=True, exist_ok=True)
    company = job.get("company") or "the company"
    try:
        content = llm.chat(
            [
                {"role": "system", "content": EMAIL_SYSTEM + guard.exclusion_prompt()},
                {
                    "role": "user",
                    "content": (
                        f"Role:\n{_job_block(job)}\n\n"
                        f"Candidate background:\n{background}\n\n"
                        f"Candidate name: {config.CANDIDATE_NAME}"
                    ),
                },
            ]
        )
    except RuntimeError:
        logger.exception("Recruiter email generation failed for job %d", job["id"])
        return None

    content, _, _ = guard.check(content, f"Recruiter email for job {job['id']}")
    if content is None:
        return None

    path = config.EMAIL_DIR / f"{job['id']:04d}_{_slug(job.get('company'))}_email.md"
    header = f"# Recruiter email — {job['title']} @ {company}\n\n"
    path.write_text(header + content + "\n", encoding="utf-8")
    return path


def copy_to_clipboard(text: str) -> bool:
    for tool in CLIPBOARD_TOOLS:
        if shutil.which(tool[0]):
            try:
                subprocess.run(list(tool), input=text.encode(), check=True,
                               timeout=10)
                return True
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                    OSError):
                continue
    return False


def open_in_browser(url: str) -> None:
    try:
        subprocess.Popen(
            ["xdg-open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        logger.warning("Could not open a browser for %s", url)


def prep(job_id: int) -> None:
    conn = db.connect()
    db.init_db(conn)

    job = get_job(conn, job_id)
    if job is None:
        print(f"No job with id {job_id}. Try: python main.py list")
        conn.close()
        return

    # Refresh profile context from profile_docs/ if documents exist.
    background = _background()

    # Cover letter: use the existing one or generate it fresh.
    letter_blocked = False
    if not job.get("cover_letter"):
        logger.info("Generating cover letter for job %d...", job_id)
        try:
            letter = cover_letter.generate_letter(
                job, delay_before=False, fast=True
            )
        except RuntimeError:
            logger.exception("Cover letter generation failed for job %d", job_id)
            letter = None

        if letter:
            cover_letter.save_letter(conn, job_id, letter)
            job["cover_letter"] = letter
        else:
            letter_blocked = True

    path_letter = None
    if job.get("cover_letter"):
        path_letter = cover_letter.export_letter(job, job["cover_letter"])

    path_resume = generate_tailored_resume(job, background)
    path_email = generate_recruiter_email(job, background)

    if job.get("status") == "new":
        conn.execute(
            "UPDATE jobs SET status = 'prepared' WHERE id = ?", (job_id,)
        )
        conn.commit()
    conn.close()

    # Never copy a blocked letter to the clipboard -- that is the exact path
    # by which a fabricated claim reaches an employer.
    copied = False
    if path_letter and job.get("cover_letter"):
        copied = copy_to_clipboard(job["cover_letter"])
    open_in_browser(job["url"])

    print()
    print("Application packet ready:")
    if letter_blocked:
        print("  !! COVER LETTER BLOCKED by the fabrication guard.")
        print("     The draft claimed experience you do not have. Read the")
        print("     posting and write this one by hand.")
    if path_letter:
        print(f"  Cover letter: {path_letter}")
    if path_resume:
        print(f"  Tailored resume: {path_resume}")
    else:
        print("  Tailored resume: BLOCKED - review manually.")
    if path_email:
        print(f"  Recruiter email: {path_email}")
    else:
        print("  Recruiter email: BLOCKED - review manually.")
    if copied:
        print("  Cover letter copied to your clipboard.")
    else:
        print("  (Install xclip or wl-clipboard for automatic clipboard copy.)")
    print(f"  Job page opened in your browser: {job['url']}")
    print()
    print(f"When you've submitted, mark it applied:  python main.py apply {job_id}")