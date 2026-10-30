-- Job leads and application tracker

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    company TEXT,
    location TEXT,
    url TEXT UNIQUE,
    board TEXT,
    salary TEXT,
    description TEXT,
    match_score REAL,
    cover_letter TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    date_found TEXT NOT NULL DEFAULT (date('now')),
    date_applied TEXT,
    notes TEXT,

    -- Application tracking (added 2026-10-01).
    -- Without date_responded there is no way to compute a response rate or
    -- time-to-response, which was the whole point of tracking applications.
    date_responded TEXT,      -- first employer contact of any kind
    responded_kind TEXT,      -- response | interview | offer | rejected
    search_term TEXT,         -- which SEARCH_TERMS query surfaced this job
    contact_name TEXT,        -- recruiter / hiring manager
    contact_email TEXT,

    -- When the EMPLOYER posted the job (distinct from date_found, which is when
    -- this pipeline first saw it). Remote boards publish this; JobSpy boards
    -- often do not, so it stays NULL for those rows. Early applicants get
    -- disproportionately more replies, so the digest ranks fresh postings first.
    date_posted TEXT
);

-- Append-only timeline. jobs.status is overwritten in place, so a job that
-- goes applied -> interview -> rejected loses the earlier dates and the funnel
-- cannot be reconstructed. Events preserve the history.
CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    event_date TEXT NOT NULL DEFAULT (date('now')),
    kind TEXT NOT NULL,
    detail TEXT,
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_events_job ON application_events(job_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_applied ON jobs(date_applied);
-- idx_jobs_posted is created in db.init_db() AFTER the column migrations run.
-- It cannot live here: on a database created by an older schema, jobs already
-- exists so CREATE TABLE IF NOT EXISTS is a no-op, and this index would then
-- reference a column the ALTER TABLE migration has not added yet.
