"""GET /dumps: the dated CC BY-SA 4.0 Parquet dump folders read-only.

The listing names the latest dump's files with sizes; /{date}/{name}
streams one file with its content type. Every response carries
``X-Robots-Tag: noindex, nofollow``: the dumps are public but hard to
discover, so crawlers stay away. Paths are strict allowlists (a date,
one file-name segment), so no traversal can leave the dumps root, and
what is served is what jobs/export_dumps.py wrote."""

import html
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from ..config import get_settings

router = APIRouter(prefix="/dumps", tags=["public"])

DUMP_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# One path segment of a dump file: no separators, no dot tricks.
DUMP_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

MEDIA_TYPES = {
    ".json": "application/json",
    ".parquet": "application/vnd.apache.parquet",
    ".txt": "text/tab-separated-values; charset=utf-8",
}

NOINDEX = {"X-Robots-Tag": "noindex, nofollow"}


def dumps_root() -> Path:
    return Path(get_settings().landing_dir) / "dumps"


def _latest(root: Path) -> Path | None:
    if not root.is_dir():
        return None
    dated = sorted(p for p in root.iterdir() if p.is_dir() and DUMP_DATE.match(p.name))
    return dated[-1] if dated else None


def _resolve(date: str, name: str) -> Path:
    if not DUMP_DATE.match(date):
        raise HTTPException(404, "no such dump")
    if not DUMP_FILE.match(name) or ".." in name:
        raise HTTPException(404, "no such file")
    root = dumps_root().resolve()
    path = (root / date / name).resolve()
    if root not in path.parents:
        raise HTTPException(404, "no such file")
    return path


@router.get("", response_class=HTMLResponse)
async def list_dumps() -> HTMLResponse:
    """The files of the latest dump, sizes included; earlier dump dates
    stay fetchable by their path."""
    latest = _latest(dumps_root())
    if latest is None:
        raise HTTPException(404, "no dump yet: jobs/export_dumps.py writes one")
    files = sorted((p.name, p.stat().st_size) for p in latest.iterdir() if p.is_file())
    rows = "".join(
        f'<tr><td><a href="/dumps/{latest.name}/{html.escape(name)}">{html.escape(name)}</a></td>'
        f"<td>{size}</td></tr>"
        for name, size in files
    )
    return HTMLResponse(
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="robots" content="noindex,nofollow">'
        f"<title>Open Journal Browser data dump {html.escape(latest.name)}</title></head>"
        "<body><h1>"
        f"Open Journal Browser data dump {html.escape(latest.name)}"
        '</h1><p>Data under <a href="https://creativecommons.org/licenses/by-sa/4.0/">'
        "CC BY-SA 4.0</a>. One Parquet file per public table, a KBART title "
        "list, and a manifest with row counts, schemas, and checksums.</p>"
        f"<table><tbody>{rows}</tbody></table></body></html>",
        headers=NOINDEX,
    )


@router.get("/{date}/{name}")
async def read_dump_file(date: str, name: str) -> FileResponse:
    """One file of one dated dump, bytes as written."""
    path = _resolve(date, name)
    if not path.is_file():
        raise HTTPException(404, "no such file")
    media = MEDIA_TYPES.get(path.suffix, "text/plain; charset=utf-8")
    return FileResponse(path, media_type=media, filename=name, headers=NOINDEX)
