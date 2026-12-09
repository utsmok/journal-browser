"""Land the ECB euro foreign-exchange reference rates zip.

Usage: uv run python jobs/fetch_ecb_rates.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from journal_browser.harvest.ecb_rates import main
from journal_browser.jobrunner import run_job

if __name__ == "__main__":
    run_job(main)
