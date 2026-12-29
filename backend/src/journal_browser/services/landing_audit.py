"""Audit of the landing store: every ``raw_files`` row against its file.

The audit reads files and the database and makes no network request.
``verdict`` judges one file against its row:

- ``ok``: the file is there and its size and sha256 match the row.
- ``missing``: the path does not exist.
- ``lfs_pointer``: the file holds a Git LFS pointer instead of the data
  (its first line is ``version https://git-lfs.github.com/spec/v1``), so
  the download saved the stub and not the file.
- ``size_mismatch``: the file's size differs from the row's.
- ``hash_mismatch``: the file's sha256 differs from the row's.

``ingest.store_raw_file`` never rewrites a path that exists, so a stub
stays until ``audit`` runs with ``repair=True``: it deletes the file and
every row that points at it, and the next harvest fetches it again.
"""

import hashlib
import os
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from journal_browser.config import get_settings
from journal_browser.models import RawFile

#: The first line of a Git LFS pointer file.
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"

VERDICTS = ("ok", "missing", "lfs_pointer", "size_mismatch", "hash_mismatch")


def verdict(path: Path, content_hash: str, size_bytes: int) -> str:
    """Judge the file at ``path`` against one ``raw_files`` row."""
    try:
        with path.open("rb") as stream:
            if stream.read(len(LFS_POINTER)) == LFS_POINTER:
                return "lfs_pointer"
            if os.fstat(stream.fileno()).st_size != size_bytes:
                return "size_mismatch"
            stream.seek(0)
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return "missing"
    return "ok" if digest == content_hash else "hash_mismatch"


async def audit(
    session: AsyncSession, *, repair: bool = False, limit: int | None = None
) -> dict[str, Any]:
    """Judge every ``raw_files`` row in id order, the first ``limit`` when given.

    Returns ``rows`` (how many were judged), ``counts`` per verdict and
    ``bad``, one entry per row that is not ``ok`` with its source,
    entity_type, source_pk, path and verdict. With ``repair`` it also
    deletes every bad file and every row that points at such a file, in
    the session's transaction; the caller commits. Raises RuntimeError
    when rows exist and the landing dir is not there: stored paths
    resolve against the working directory, and from the wrong one every
    file would read as missing.
    """
    query = select(RawFile).order_by(RawFile.id)
    if limit is not None:
        query = query.limit(limit)
    rows = list((await session.execute(query)).scalars())
    landing = Path(get_settings().landing_dir)
    if rows and not landing.is_dir():
        raise RuntimeError(f"landing dir {landing} not found from {Path.cwd()}; run from backend/")
    # Files are content-addressed, so several rows can name one file: judge it once.
    judged: dict[tuple[str, str, int], str] = {}
    counts = dict.fromkeys(VERDICTS, 0)
    bad: list[dict[str, str]] = []
    for row in rows:
        key = (row.path, row.content_hash, row.size_bytes)
        if key not in judged:
            judged[key] = verdict(Path(row.path), row.content_hash, row.size_bytes)
        counts[judged[key]] += 1
        if judged[key] != "ok":
            bad.append(
                {
                    "verdict": judged[key],
                    "source": row.source,
                    "entity_type": row.entity_type,
                    "source_pk": row.source_pk,
                    "path": row.path,
                }
            )
    if repair and bad:
        paths = sorted({entry["path"] for entry in bad})
        await session.execute(delete(RawFile).where(RawFile.path.in_(paths)))
        for path in paths:
            Path(path).unlink(missing_ok=True)
    return {"rows": len(rows), "counts": counts, "bad": bad}
