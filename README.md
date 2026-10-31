# job_search

A local job search pipeline. It pulls listings from job boards, scores each one against your profile, and writes tailored cover letters, resumes and recruiter emails with a local LLM. Everything runs on your machine: no cloud API costs, and your resume never leaves your computer.

## What it does

1. **Scrapes** Indeed (via [JobSpy](https://github.com/Bunsly/JobSpy)) plus the Remotive and Himalayas remote-job APIs
2. **Scores** every job 0 to 100 on title match, pay, location, skills in the description, and how recently it was posted, with penalties for requirements you don't meet
3. **Writes** two-pass cover letters, tailored resumes and recruiter emails with a local model through [Ollama](https://ollama.com), grounded only in your own documents
4. **Guards** against fabrication: generated text is checked so it can't claim skills or experience you don't have
5. **Tracks** every application, status and note in SQLite, with a daily digest and follow-up reminders

## Requirements

- Python 3.12
- [Ollama](https://ollama.com) with a model pulled (default: `qwen2.5:14b`)

## Setup

```bash
git clone https://github.com/SimonsonM/job_search
cd job_search
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
ollama pull qwen2.5:14b
cp config_local.example.py config_local.py
```

Then:

1. **Fill in `config_local.py`** with your name, a short profile summary, and the search settings described below.
2. **Add your documents.** Put your resume and LinkedIn export (PDF, DOCX, TXT or MD) in `profile_docs/`, then run `python main.py profile`. The extracted text is cached and used in every letter, resume and email.

## Configuration

`config.py` holds the defaults. Anything you set in `config_local.py` overrides them, and that file is gitignored, so your details are never committed. The settings worth changing:

| Setting | What it controls |
|---|---|
| `SEARCH_TERMS` | Job titles and keywords to search for |
| `LOCATION`, `IS_REMOTE` | Where to search, and whether to keep only remote roles |
| `CORPORATE_HOURLY_MIN/MAX`, `CORPORATE_SALARY_MIN/MAX` | The pay range that scores full points |
| `PROFILE_SKILLS` | Skill groups that earn points when a description asks for them |
| `DISQUALIFIERS` | Requirements you don't meet (certifications, clearances), each with a penalty |
| `PROFILE_EXCLUSIONS` | Experience the writer must never claim for you |
| `OLLAMA_MODEL` | Which local model writes your documents |

The defaults are tuned for program, project and operations roles. Replace `SEARCH_TERMS` and `PROFILE_SKILLS` with your own field.

## Usage

```bash
python main.py run                      # full pipeline: scrape, score, digest, cover letters
python main.py run --fast --limit 5     # skip LLM delays, cap cover letters at 5

python main.py search                   # scrape only
python main.py score                    # re-score and show top matches
python main.py list                     # top jobs by score
python main.py digest                   # write digests/YYYY-MM-DD.md
```

### Applying

```bash
python main.py prep 187                 # build the packet for job 187
python main.py apply 187                # after you submit, mark it applied
```

`prep` builds a tailored resume, cover letter and recruiter email, copies the letter to your clipboard, and opens the application page. You review and submit it yourself.

### Tracking

```bash
python main.py status 187 interview     # set any status
python main.py note 187 "Recruiter call Friday"
python main.py followups                # applied 7+ days ago with no movement
```

### Daily run

Add to your crontab (`crontab -e`) to run every morning at 7:

```
0 7 * * * /path/to/job_search/run_daily.sh
```

It scrapes, scores, writes the digest and up to 5 cover letters, and logs to `logs/`.

## Privacy

Your profile, documents, generated letters and tracking database are all gitignored. Nothing is sent anywhere except searches to the job boards and requests to your local Ollama server.

## License

MIT
