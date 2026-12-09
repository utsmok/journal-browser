"""Ingest hosted institutions' own agreements from the OA Forward registry.

Pass --allow-drop to accept a run whose agreement counts fell more than 30
percent below the last full run (the drop guard).
"""

from journal_browser.harvest.oaforward import main
from journal_browser.jobrunner import run_job

if __name__ == "__main__":
    run_job(main, drop_guard=True)
