"""Re-score author identities under the bibliocanon person_match cascade
(JB-18): every row the cascade recomputes gets the new engine's
status/method/confidence; curated rows (any row with an admin status
flip in status_changes) are preserved by the resolver's sticky upsert.

--dry-run computes the whole pass without writing (the sink collects the
rows, the cache epoch stays put) and writes a diff report against the
rows stored today: new matches, lost matches, changed matches (status /
method / confidence), curated rows the pass would leave untouched, and
stale rows the pass no longer emits (they are never deleted; the review
surface still shows them). Changed rows are bucketed by name script
(Han / Hangul / other non-Latin / Latin multi-token / mononym) so
regressions surface per region.

uv run python jobs/rescore_author_identities.py [--institution ut]
    [--dry-run] [--report backend/.audit/2026-12-20-jb18-rescore/diff.json]

Without --dry-run this performs the real re-score (writes author_identities
under the sticky rules); run the dry run first and audit the report.
"""

import asyncio
import json
from collections import Counter
from pathlib import Path

from bibliocanon.person_match import has_non_latin, norm_text
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.author_ids import resolve_author_ids
from journal_browser.harvest.common import resolve_institution
from journal_browser.models import AuthorIdentity, StatusChangeLog
from journal_browser.queries import get_active_institutions

REPORT_DIR = Path(__file__).resolve().parent.parent / ".audit" / "2026-12-20-jb18-rescore"


def name_bucket(author_name: str | None) -> str:
    """Coarse script/shape bucket for the diff report's per-region counts."""
    if not author_name:
        return "unknown"
    folded = norm_text(author_name)
    if not folded:
        return "unknown"
    if has_non_latin(author_name):
        if any("\uac00" <= ch <= "\ud7af" for ch in author_name):
            return "hangul"
        if any("\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff" for ch in author_name):
            return "han"
        return "non_latin_other"
    if " " not in author_name.strip():
        return "mononym_latin"
    return "latin_multi"


def row_key(row: AuthorIdentity | dict) -> tuple:
    if isinstance(row, dict):
        return (row["institution_id"], row["author_pure_uuid"], row["source"], row["external_id"])
    return (row.institution_id, row.author_pure_uuid, row.source, row.external_id)


def row_vals(row: AuthorIdentity | dict) -> dict:
    if isinstance(row, dict):
        return {
            "status": row["status"],
            "method": row["method"],
            "confidence": row["confidence"],
            "n_works": row["n_works"],
            "orcid_corroborated": row["orcid_corroborated"],
        }
    return {
        "status": row.status,
        "method": row.method,
        "confidence": row.confidence,
        "n_works": row.n_works,
        "orcid_corroborated": row.orcid_corroborated,
    }


async def current_rows(session) -> dict[tuple, AuthorIdentity]:
    rows = (await session.execute(select(AuthorIdentity))).scalars()
    return {row_key(r): r for r in rows}


async def curated_keys(session) -> set[tuple]:
    """Primary keys of rows an admin flipped at least once (the sticky
    set: the resolver's upsert never lowers these statuses)."""
    logs = (
        await session.execute(
            select(StatusChangeLog.row_key).where(StatusChangeLog.table_name == "author_identities")
        )
    ).all()
    out = set()
    for (rk,) in logs:
        if not isinstance(rk, dict):
            continue
        try:
            out.add((rk["institution_id"], rk["author_pure_uuid"], rk["source"], rk["external_id"]))
        except KeyError:
            continue
    return out


def build_diff(current: dict, curated: set, computed: list[dict]) -> dict:
    """Predicted final state (computed rows, curated statuses pinned)
    against the rows stored now."""
    new = []
    changed = []
    curated_guarded = []
    curated_unchanged = 0
    unchanged = []
    computed_keys = {row_key(r) for r in computed}
    for row in computed:
        key = row_key(row)
        vals = row_vals(row)
        cur = current.get(key)
        if cur is None:
            new.append(
                {
                    "key": key,
                    "author_name": (row.get("evidence") or {}).get("author_name"),
                    **vals,
                }
            )
        elif key in curated:
            if vals["status"] != cur.status:
                curated_guarded.append(
                    {
                        "key": key,
                        "stored": {"status": cur.status, "method": cur.method},
                        "computed": {"status": vals["status"], "method": vals["method"]},
                    }
                )
            else:
                curated_unchanged += 1
        elif (
            vals["status"] != cur.status
            or vals["method"] != cur.method
            or vals["confidence"] != cur.confidence
            or vals["n_works"] != cur.n_works
            or vals["orcid_corroborated"] != cur.orcid_corroborated
        ):
            changed.append(
                {
                    "key": key,
                    "author_name": row.get("evidence", {}).get("author_name"),
                    "stored": {
                        "status": cur.status,
                        "method": cur.method,
                        "confidence": cur.confidence,
                    },
                    "computed": vals,
                }
            )
        else:
            unchanged.append(key)
    stale = [
        {"key": key, "stored": {"status": c.status, "method": c.method}}
        for key, c in current.items()
        if key not in computed_keys
    ]
    buckets: Counter = Counter()
    for item in new + changed:
        author = item.get("author_name")
        buckets[name_bucket(author if isinstance(author, str) else None)] += 1
    return {
        "totals": {
            "stored": len(current),
            "computed": len(computed),
            "new": len(new),
            "changed": len(changed),
            "unchanged": len(unchanged) - curated_unchanged,
            "curated_guarded": len(curated_guarded),
            "curated_unchanged": curated_unchanged,
            "stale_not_recomputed": len(stale),
            "buckets": dict(buckets),
        },
        "new": new,
        "changed": changed,
        "curated_guarded": curated_guarded,
        "stale": stale,
    }


def render_markdown(diff: dict) -> str:
    t = diff["totals"]
    lines = [
        "# JB-18 re-score dry run",
        "",
        f"- stored rows: {t['stored']}",
        f"- computed rows: {t['computed']}",
        f"- new matches: {t['new']}",
        f"- changed matches: {t['changed']}",
        f"- unchanged: {t['unchanged']}",
        f"- curated rows guarded (sticky keeps the stored status): {len(diff['curated_guarded'])}",
        f"- stale rows not recomputed (kept as stored): {t['stale_not_recomputed']}",
        f"- changed/new by name bucket: {json.dumps(t['buckets'], sort_keys=True)}",
        "",
        "## Changed rows (stored -> computed)",
        "",
        "| author | key | status | method | confidence |",
        "|---|---|---|---|---|",
    ]
    for item in diff["changed"]:
        key = ":".join(str(part) for part in item["key"])
        lines.append(
            f"| {item.get('author_name') or ''} | {key} "
            f"| {item['stored']['status']} -> {item['computed']['status']} "
            f"| {item['stored']['method']} -> {item['computed']['method']} "
            f"| {item['stored']['confidence']} -> {item['computed']['confidence']} |"
        )
    lines += [
        "",
        "## New rows",
        "",
        "| author | key | status | method |",
        "|---|---|---|---|",
    ]
    for item in diff["new"]:
        key = ":".join(str(part) for part in item["key"])
        lines.append(
            f"| {item.get('author_name') or ''} | {key} | {item['status']} | {item['method']} |"
        )
    return "\n".join(lines) + "\n"


async def main(code: str | None, dry_run: bool, report_dir: Path) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        per_inst: dict[str, dict] = {}
        for institution in institutions:
            current = await current_rows(session)
            curated = await curated_keys(session)
            computed: list[dict] = []
            stats = await resolve_author_ids(
                session,
                institution,
                run_sweeps=False,
                dry_run=dry_run,
                collect=computed,
            )
            iid = institution.id
            current = {k: v for k, v in current.items() if k[0] == iid}
            curated = {k for k in curated if k[0] == iid}
            diff = build_diff(current, curated, computed)
            per_inst[institution.code or str(iid)] = {
                "stats": {k: v for k, v in stats.items() if k != "seconds"},
                "diff": diff,
            }
    await engine.dispose()
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "diff.json").write_text(json.dumps(per_inst, indent=1, default=str))
    for code_, payload in per_inst.items():
        (report_dir / f"diff-{code_}.md").write_text(render_markdown(payload["diff"]))
    summary = {
        inst: {
            "stored": p["diff"]["totals"]["stored"],
            "computed": p["diff"]["totals"]["computed"],
            "new": p["diff"]["totals"]["new"],
            "changed": p["diff"]["totals"]["changed"],
            "curated_guarded": len(p["diff"]["curated_guarded"]),
            "stale": p["diff"]["totals"]["stale_not_recomputed"],
            "buckets": p["diff"]["totals"]["buckets"],
        }
        for inst, p in per_inst.items()
    }
    print(json.dumps({"dry_run": dry_run, "report": str(report_dir), "summary": summary}))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="compute the re-score without writing; write the diff report",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=REPORT_DIR,
        help="report directory (default: backend/.audit/2026-12-20-jb18-rescore)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.dry_run, args.report_dir))
