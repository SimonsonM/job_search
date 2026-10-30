"""Fabrication guard.

An earlier session left a throwaway parser-test fixture (``profile_docs/
sample_resume.txt``) full of invented experience. That text was cached into
``profile_context.txt``, fed to the LLM, and one fabricated claim reached a real
cover letter -- for a SCADA project manager role, the letter claimed the
candidate was "well-suited to contribute effectively to your SCADA systems".
The candidate has no SCADA experience.

Two layers prevent a repeat:

1. ``exclusion_prompt()`` injects ``config.PROFILE_EXCLUSIONS`` into every LLM
   prompt as a hard negative constraint. This matters because a job description
   for a SCADA/OT role is full of that vocabulary, and a tailoring model will
   happily echo it back as if it were the candidate's own experience.
2. ``scan()`` checks generated output before it is saved or shown, so a
   hallucination is caught rather than sent to an employer.
"""

import logging
import re

import config

logger = logging.getLogger(__name__)


def term_in(text: str, term: str) -> bool:
    """Case-insensitive whole-term match (so "SIEM" does not hit "Siemens")."""
    pattern = r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?:s|es)?(?![a-z0-9])"
    return re.search(pattern, text.lower()) is not None


def exclusions() -> list[str]:
    """Terms the candidate must never be described as having (hard block)."""
    return list(getattr(config, "PROFILE_EXCLUSIONS", []) or [])


def unverified() -> list[str]:
    """Claims that are plausible but unconfirmed (warn only, never block)."""
    return list(getattr(config, "PROFILE_UNVERIFIED", []) or [])


def exclusion_prompt() -> str:
    """Negative-constraint block for LLM system prompts."""
    blocked, soft = exclusions(), unverified()
    if not blocked and not soft:
        return ""

    parts = []
    if blocked:
        listed = "\n".join(f"- {item}" for item in blocked)
        parts.append(
            "NEVER state or imply the candidate has any of the following. "
            "They are not part of his background, even when the job "
            "description is full of them:\n"
            f"{listed}\n"
            "If a role requires something he does not have, omit it or address "
            "it honestly as an area he is actively building -- never claim "
            "prior experience with it."
        )
    if soft:
        listed = "\n".join(f"- {item}" for item in soft)
        parts.append(
            "These are NOT confirmed parts of his background. Do not invent "
            "specifics about them; if you must mention them, keep it brief and "
            "tie it to something his resume actually supports:\n"
            f"{listed}"
        )
    return "\n\n" + "\n\n".join(parts)


def scan(text: str | None) -> tuple[list[str], list[str]]:
    """Return ``(blocking, warning)`` terms found in generated text."""
    if not text:
        return [], []
    blocking = [t for t in exclusions() if term_in(text, t)]
    warnings = [t for t in unverified() if term_in(text, t)]
    return blocking, warnings


def check(text: str | None, label: str) -> tuple[str | None, list[str], list[str]]:
    """Validate generated text before it is saved or shown.

    Returns ``(text, blocking, warnings)``. When a blocking term is found the
    text is discarded (returned as ``None``) so a fabricated claim can never be
    written to disk, stored in the database, or copied to the clipboard.
    Warnings are reported but the text is returned unchanged.
    """
    blocking, warnings = scan(text)

    if blocking:
        logger.error(
            "%s BLOCKED - generated text claimed excluded experience: %s",
            label,
            ", ".join(blocking),
        )
        return None, blocking, warnings

    if warnings:
        logger.warning(
            "%s uses unconfirmed claims - verify before sending: %s",
            label,
            ", ".join(warnings),
        )

    return text, blocking, warnings
