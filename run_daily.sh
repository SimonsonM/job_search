#!/usr/bin/env bash
# Daily automated job search run: scrape -> score -> digest -> up to 5 letters.
#
# Add to crontab (edit with: crontab -e), e.g. every morning at 7:00 AM:
#   0 7 * * * /path/to/job_search/run_daily.sh
set -euo pipefail
cd "$(dirname "$0")"
source .venv/bin/activate
mkdir -p logs
python main.py run --fast --limit 5 >> "logs/$(date +%F).log" 2>&1