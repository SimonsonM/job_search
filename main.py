"""CLI for the job search pipeline."""

import argparse
import logging
from datetime import date

import config
import cover_letter
import db
import digest
import filter
import prep
import profile_builder
import remote_scraper
import scraper
import stats

logger = logging.getLogger(__name__)


def cmd_run(args) -> None:
    """Full pipeline: scrape -> score -> digest -> cover letters."""
    scraper.run()
    if not args.no_remote:
        remote_scraper.run()
    filter.update_scores()
    digest.run()
    cover_letter.generate_all(limit=args.limit, fast=args.fast)


def cmd_search(args) -> None:
    scraper.run()


def cmd_remote(args) -> None:
    """Pull the remote-only boards (Remotive, Himalayas)."""
    new = remote_scraper.run()
    print(f"\n{new} new remote jobs stored.")
    print("Next:  python main.py score   then   python main.py digest")


def cmd_score(args) -> None:
    filter.run()


def cmd_letters(args) -> None:
    cover_letter.run(limit=args.limit, fast=args.fast)


def cmd_digest(args) -> None:
    digest.run(top_n=args.top)


def cmd_list(args) -> None:
    conn = db.connect()
    db.init_db(conn)
    if args.status:
        rows = conn.execute(
            """
            SELECT * FROM jobs
            WHERE status = ?
            ORDER BY match_score DESC, date_found DESC
            LIMIT ?
            """,
            (args.status, args.number),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM jobs
            ORDER BY match_score DESC, date_found DESC
            LIMIT ?
            """,
            (args.number,),
        ).fetchall()
    conn.close()

    if not rows:
        print("No jobs found.")
        return

    print(f"{'ID':>5}  {'Score':>5}  {'Status':<9}  {'Title':<45}  Company")
    print("-" * 110)
    for row in rows:
        title = (row["title"] or "")[:45]
        company = (row["company"] or "?")[:35]
        print(
            f"{row['id']:>5}  {row['match_score'] or 0:>5.0f}"
            f"  {row['status']:<9}  {title:<45}  {company}"
        )
    print(
        "\nTip: python main.py list <status>   e.g. new, applied,"
        " interview, rejected"
    )


def cmd_apply(args) -> None:
    if not _valid_date(args.date):
        print(f"Bad --date {args.date!r}; use YYYY-MM-DD.")
        return
    conn = db.connect()
    db.init_db(conn)
    ok = stats.mark_applied(conn, args.ids, when=args.date)
    conn.close()

    for job_id in args.ids:
        if job_id in ok:
            print(f"Job {job_id} marked applied.")
        else:
            print(f"No job with id {job_id}.")

    if ok:
        print("\nResponse rate:  python main.py stats")


def _valid_date(value) -> bool:
    if value is None:
        return True
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def cmd_status(args) -> None:
    if args.new_status not in stats.STATUS_ORDER:
        print(f"Unknown status {args.new_status!r}. Use one of: "
              + ", ".join(stats.STATUS_ORDER))
        return
    if not _valid_date(args.date):
        print(f"Bad --date {args.date!r}; use YYYY-MM-DD.")
        return
    conn = db.connect()
    db.init_db(conn)
    ok = stats.set_status(
        conn, args.id, args.new_status, when=args.date, detail=args.note
    )
    conn.close()

    if not ok:
        print(f"No job with id {args.id}.")
        return

    print(f"Job {args.id} status set to {args.new_status}.")
    if args.new_status in stats.RESPONSE_STATUSES:
        print("Recorded as an employer response - it now counts in the")
        print("response rate:  python main.py stats")


def cmd_note(args) -> None:
    conn = db.connect()
    row = conn.execute(
        "SELECT notes FROM jobs WHERE id = ?", (args.id,)
    ).fetchone()
    if row is None:
        print(f"No job with id {args.id}.")
        conn.close()
        return

    entry = f"[{date.today().isoformat()}] {args.text}"
    existing = (row["notes"] or "").strip()
    notes = f"{existing}\n{entry}" if existing else entry
    conn.execute("UPDATE jobs SET notes = ? WHERE id = ?", (notes, args.id))
    conn.commit()
    conn.close()
    print(f"Note added to job {args.id}.")


def cmd_profile(args) -> None:
    profile_builder.run()


def cmd_prep(args) -> None:
    prep.prep(args.id)


def cmd_followups(args) -> None:
    conn = db.connect()
    db.init_db(conn)
    rows = conn.execute(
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
    conn.close()

    if not rows:
        print(
            f"No follow-ups needed (nothing unanswered {config.FOLLOWUP_DAYS}+"
            " days after applying)."
        )
        return

    print(
        f"Follow-ups suggested (applied {config.FOLLOWUP_DAYS}+ days ago,"
        " no response):"
    )
    for row in rows:
        who = f" [{row['contact_name']}]" if row["contact_name"] else ""
        print(
            f"  Job {row['id']:>4}  {row['title']}"
            f" — {row['company'] or '?'}{who}"
            f" (applied {row['date_applied']}, {row['days']} days ago)"
        )


def cmd_stats(args) -> None:
    stats.report()


def cmd_timeline(args) -> None:
    conn = db.connect()
    db.init_db(conn)
    job = conn.execute(
        "SELECT id, title, company, status, date_applied, date_responded,"
        " responded_kind, contact_name, contact_email, url"
        " FROM jobs WHERE id = ?",
        (args.id,),
    ).fetchone()
    if job is None:
        print(f"No job with id {args.id}.")
        conn.close()
        return

    events = stats.timeline(conn, job["id"])
    notes = conn.execute(
        "SELECT notes FROM jobs WHERE id = ?", (args.id,)
    ).fetchone()["notes"]
    conn.close()

    print()
    print(f"Job {job['id']} — {job['title']} @ {job['company'] or '?'}")
    print(f"  Status:        {job['status']}")
    print(f"  Applied:       {job['date_applied'] or '-'}")
    print(f"  Responded:     {job['date_responded'] or '-'}"
          + (f" ({job['responded_kind']})" if job["responded_kind"] else ""))
    if job["contact_name"] or job["contact_email"]:
        print(f"  Contact:       {job['contact_name'] or ''}"
              f" {job['contact_email'] or ''}".rstrip())
    print(f"  Apply link:    {job['url'] or '?'}")

    print()
    print("  Timeline:")
    if not events:
        print("    (no recorded events)")
    for ev in events:
        detail = f" — {ev['detail']}" if ev["detail"] else ""
        print(f"    {ev['event_date']}  {ev['kind']}{detail}")

    if notes and notes.strip():
        print()
        print("  Notes:")
        for line in notes.strip().splitlines():
            print(f"    {line}")
    print()


def cmd_contact(args) -> None:
    conn = db.connect()
    db.init_db(conn)
    ok = stats.set_contact(conn, args.id, name=args.name, email=args.email)
    conn.close()
    if not ok:
        print(f"No job with id {args.id}, or nothing to update.")
        return
    print(f"Contact saved for job {args.id}.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Job search pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "run", help="Full pipeline: scrape, score, digest, cover letters"
    )
    p.add_argument("--limit", type=int, default=None,
                   help="Max cover letters this run")
    p.add_argument("--fast", action="store_true",
                   help="Skip randomized delays (local Ollama only)")
    p.add_argument("--no-remote", action="store_true",
                   help="Skip the remote-only boards (Remotive, Himalayas)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("search", help="Scrape job boards into the database")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser(
        "remote",
        help="Pull remote-only boards (Remotive, Himalayas) with posting dates",
    )
    p.set_defaults(func=cmd_remote)

    p = sub.add_parser("score", help="Re-score all jobs and show top matches")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("letters", help="Generate cover letters for top matches")
    p.add_argument("--limit", type=int, default=None,
                   help="Max letters this run")
    p.add_argument("--fast", action="store_true",
                   help="Skip randomized delays (local Ollama only)")
    p.set_defaults(func=cmd_letters)

    p = sub.add_parser("digest", help="Write today's digest (top matches + stats)")
    p.add_argument("--top", type=int, default=10,
                   help="How many top matches to include")
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("list", help="List jobs by score (optionally by status)")
    p.add_argument("status", nargs="?", default=None,
                   help="Filter by status: new, applied, interview, rejected...")
    p.add_argument("-n", "--number", type=int, default=25,
                   help="How many rows to show (default 25)")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("apply", help="Mark job(s) as applied")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--date", default=None,
                   help="Backdate the application (YYYY-MM-DD)")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("status", help="Set a job's status")
    p.add_argument("id", type=int)
    p.add_argument(
        "new_status",
        help=", ".join(stats.STATUS_ORDER),
    )
    p.add_argument("--date", default=None,
                   help="Backdate the change (YYYY-MM-DD)")
    p.add_argument("--note", default=None,
                   help="Detail recorded in the timeline")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("note", help="Append a dated note to a job")
    p.add_argument("id", type=int)
    p.add_argument("text", help="Note text")
    p.set_defaults(func=cmd_note)

    p = sub.add_parser(
        "contact", help="Record the recruiter / hiring manager for a job"
    )
    p.add_argument("id", type=int)
    p.add_argument("--name", default=None, help="Contact name")
    p.add_argument("--email", default=None, help="Contact email")
    p.set_defaults(func=cmd_contact)

    p = sub.add_parser(
        "timeline", help="Show a job's full application history"
    )
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_timeline)

    p = sub.add_parser(
        "stats",
        help="Application funnel + response rate (overall, by board,"
             " search term and match score)",
    )
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser(
        "profile", help="Rebuild profile context from documents in profile_docs/"
    )
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("prep", help="Build an application packet for one job")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_prep)

    p = sub.add_parser(
        "followups", help="List applied jobs that need a follow-up"
    )
    p.set_defaults(func=cmd_followups)

    return parser


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
