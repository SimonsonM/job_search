# job_search

An automated job search pipeline that scrapes job boards, scores leads against a candidate profile, and generates humanized cover letters — all running locally with no cloud API costs.

## What it does

1. **Scrapes** job listings from Indeed via [JobSpy](https://github.com/Bunsly/JobSpy)
2. **Scores** each job 0–100 against your target roles, rate thresholds, and location preferences
3. **Generates** two-pass humanized cover letters using a local LLM via Ollama
4. **Tracks** everything in a local SQLite database

## Stack

- Python 3.12
- [JobSpy](https://github.com/Bunsly/JobSpy) — multi-board job scraper
- [Ollama](https://ollama.com) — local LLM inference
- SQLite — application tracking database
- Devstral 24B — local coding/generation model

## Setup

```bash
git clone https://github.com/SimonsonM/job_search
cd job_search
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy the personal config template:

```bash
cp config_local.example.py config_local.py
# Edit config_local.py with your name and profile summary
```

Make sure Ollama is running with your preferred model:

```bash
ollama run devstral:24b
```

## Usage

One command per task:

```bash
python main.py run                       # full pipeline: scrape -> score -> digest -> letters
python main.py run --fast --limit 5     # skip LLM delays, cap cover letters at 5

python main.py search                   # scrape job boards only
python main.py score                    # re-score jobs and show top matches
python main.py letters --limit 3 --fast # generate cover letters only
python main.py digest                   # write digests/YYYY-MM-DD.md

python main.py list                     # top jobs by score
python main.py list applied             # filter by status
python main.py apply 42 57              # mark job(s) applied
python main.py status 42 interview      # set any status
python main.py note 42 "Recruiter call Friday"
```

Cover letters are exported to `cover_letters/` (one markdown file per letter,
with the apply link at the top) and daily digests to `digests/`.

## Your documents

Drop your resume and LinkedIn exports into `profile_docs/` (PDF, DOCX, TXT, or MD — the folder is gitignored, files never leave your machine). Then rebuild the profile context:

```bash
python main.py profile
```

The extracted text is cached in `profile_context.txt` and automatically included in cover letter prompts, tailored resumes, and recruiter emails.

## Applying to a job

One command builds the whole packet — tailored resume, cover letter, recruiter email — copies the cover letter to your clipboard, and opens the application page in your browser:

```bash
python main.py prep 187      # build packet for job 187
# paste, submit, then:
python main.py apply 187
```

Follow-ups:

```bash
python main.py followups     # applied 7+ days ago with no movement
```

## Daily automation

Add to crontab (`crontab -e`) so the pipeline runs automatically every morning:

```
0 7 * * * /path/to/job_search/run_daily.sh
```

This scrapes, scores, writes the digest, and generates up to 5 cover letters; logs go to `logs/YYYY-MM-DD`.

## Configuration

Edit `config.py` to set:
- `SEARCH_TERMS` — target role keywords
- `JOB_BOARDS` — which boards to scrape
- `LOCATION` — target location
- `CORPORATE_HOURLY_MIN / MAX` — rate thresholds for scoring
- `OLLAMA_MODEL` — which local model to use

Personal details (name, profile summary) go in `config_local.py` — gitignored, never committed.

## Project structure

```
job_search/
├── main.py            # CLI entry point
├── scraper.py         # JobSpy-based scraper
├── filter.py          # Profile-based job scoring
├── cover_letter.py    # Two-pass humanized cover letter generator
├── digest.py          # Daily digest writer
├── db.py              # Shared SQLite helpers
├── config.py          # Search config and thresholds
├── config_local.py    # Personal profile (gitignored)
├── schema.sql         # SQLite schema
└── tracker.db         # Local job tracking database (gitignored)
```

## License

MIT
