"""Extract text from resume/LinkedIn documents in profile_docs/ and cache it
as profile context for cover letters, tailored resumes, and recruiter emails."""

import logging
import re

import config

logger = logging.getLogger(__name__)

README_NAME = "README.md"
TEXT_EXTENSIONS = {".txt", ".md", ".text"}
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".pdf", ".docx"}

# A resume plus two LinkedIn exports plus an extra document overflowed the old caps
# (6000/doc, 12000 total), and because files were walked alphabetically
# "LinkedIn.pdf" and "Resume.pdf" consumed the whole budget -- the actual
# resume could be dropped entirely. Caps are raised and, more importantly,
# documents are now ordered by usefulness rather than by filename.
PER_DOC_CAP = 9000
TOTAL_CAP = 24000

# Lower number = included first. The resume is the authoritative source; a
# LinkedIn export is supplementary narrative; anything else is context.
PRIORITY_KEYWORDS = (("resume", 0), ("cv", 0), ("linkedin", 1))
DEFAULT_PRIORITY = 2


def _priority(name: str) -> tuple[int, str]:
    lowered = name.lower()
    for keyword, rank in PRIORITY_KEYWORDS:
        if keyword in lowered:
            return rank, name
    return DEFAULT_PRIORITY, name


def _clean(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf(path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError(
            f"pypdf is not installed — run: pip install pypdf  (needed for {path.name})"
        )
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx(path) -> str:
    try:
        import docx
    except ImportError:
        raise RuntimeError(
            f"python-docx is not installed — run: pip install python-docx"
            f" (needed for {path.name})"
        )
    document = docx.Document(str(path))
    return "\n\n".join(p.text for p in document.paragraphs if p.text.strip())


def _extract(path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix == ".docx":
        return _extract_docx(path)
    return path.read_text(encoding="utf-8", errors="replace")


def extract_all() -> list[tuple[str, str]]:
    """Return (filename, text) for every supported document, best effort.

    Ordered by usefulness (resume first) so the character budget is spent on
    the authoritative document rather than whichever file sorts first.
    """
    config.PROFILE_DOCS_DIR.mkdir(parents=True, exist_ok=True)

    candidates = [
        path
        for path in config.PROFILE_DOCS_DIR.iterdir()
        if path.is_file()
        and path.name != README_NAME
        and path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    for path in config.PROFILE_DOCS_DIR.iterdir():
        if (
            path.is_file()
            and path.name != README_NAME
            and path.suffix.lower() not in SUPPORTED_EXTENSIONS
        ):
            logger.warning("Skipping unsupported file type: %s", path.name)

    docs = []
    for path in sorted(candidates, key=lambda p: _priority(p.name)):
        try:
            text = _clean(_extract(path))
        except Exception:
            logger.exception("Failed to extract %s", path.name)
            continue
        if text:
            docs.append((path.name, text))
    return docs


def _has_docs() -> bool:
    if not config.PROFILE_DOCS_DIR.exists():
        return False
    return any(
        p.is_file() and p.name != README_NAME
        for p in config.PROFILE_DOCS_DIR.iterdir()
    )


def build_context() -> str | None:
    """Extract all documents and (re)write the cached profile context."""
    docs = extract_all()
    if not docs:
        return None

    parts = []
    total = 0
    for name, text in docs:
        if total >= TOTAL_CAP:
            logger.warning("Profile context cap reached; skipping %s", name)
            break
        chunk = text[:PER_DOC_CAP]
        parts.append(f"--- From {name} ---\n{chunk}")
        total += len(chunk)

    context = "\n\n".join(parts)
    config.PROFILE_CONTEXT_PATH.write_text(context, encoding="utf-8")
    logger.info(
        "Profile context rebuilt from %d document(s): %s",
        len(docs),
        ", ".join(name for name, _ in docs),
    )
    return context


def load_context() -> str | None:
    """Return cached profile context; build it if documents exist but no cache."""
    if config.PROFILE_CONTEXT_PATH.exists():
        return config.PROFILE_CONTEXT_PATH.read_text(encoding="utf-8")
    if not _has_docs():
        return None
    return build_context()


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    context = build_context()
    if context:
        print(
            f"Profile context written to {config.PROFILE_CONTEXT_PATH}"
            f" ({len(context)} chars)."
        )
        print(
            "It is now automatically used for cover letters, tailored resumes,"
            " and recruiter emails."
        )
    else:
        print(f"No documents found in {config.PROFILE_DOCS_DIR}.")
        print(
            "Drop your resume / LinkedIn exports there (PDF, DOCX, TXT, or MD),"
            " then run: python main.py profile"
        )