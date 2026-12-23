"""Publish one dated dump directory to Zenodo as a new version (ECO-8).

Usage: uv run python jobs/publish_dumps_zenodo.py [--dumps DIR] [--date YYYY-MM-DD] [--draft]

Every dump is one version of a single Zenodo record, so the concept DOI
always resolves to the latest month. The first run creates the record;
later runs open a new version of the last published one, delete the files
it carried over, upload every file of the dump directory, set the version
metadata, and publish. Publishing is irreversible: it mints a DOI, and
Zenodo never deletes a published version. ``--draft`` stops before
publishing and prints the draft's address for a check by hand; delete or
publish that draft on zenodo.org before the next run, because Zenodo
allows one open draft per record.

State lives next to the dumps in ``zenodo.json``: the last published
deposition id and the DOI per dump date. A date already published is
skipped, so a rerun after success is a no-op. A failed upload deletes its
draft, so a rerun starts clean.

Credentials: JB_ZENODO_CLIENT_ID and JB_ZENODO_CLIENT_SECRET, a Zenodo
OAuth application allowed to deposit (client_credentials, scopes
deposit:write and deposit:actions).
"""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from bibliofabric.zenodo import ZenodoClient

from journal_browser.config import get_settings
from journal_browser.routers.dumps_public import DUMP_DATE

logger = logging.getLogger(__name__)

SITE = "https://journalbrowser.samuelmok.cc"
REPO = "https://github.com/utsmok/journal-browser"


def metadata(date: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """The Zenodo metadata block of the version for one dump date."""
    rows = {t["table"]: t["rows"] for t in manifest["tables"]}
    skg_if = manifest.get("skg_if")
    mapper_file = (
        f"<li><code>{skg_if['file']}</code>: {skg_if['entities']:,} publications that "
        "users collected with the literature mapper of the site, with identifiers, "
        "titles, authors, and topics, without abstracts, in the RDA SKG-IF format.</li>"
        if skg_if
        else ""
    )
    description = (
        "<p>Monthly data dump of the Open Journal Browser NL, a service of the "
        "University of Twente that shows Dutch researchers where to publish "
        "open access: journals, the open access deals of Dutch institutions, "
        "and the University of Twente works published in those journals.</p>"
        "<p>Files:</p><ul>"
        f"<li><code>journals.parquet</code>: {rows['journals']:,} journals with the "
        "fields the journal page shows, fused from OpenAlex, DOAJ, Crossref, Jisc, "
        "Wikidata, and the national quality lists.</li>"
        f"<li><code>works.parquet</code>: {rows['works']:,} University of Twente "
        "works from Pure, with DOI, year, type, journal, and open access status.</li>"
        f"<li><code>deals.parquet</code>: {rows['deals']:,} open access deals, from "
        "the ESAC registry and openaccess.nl.</li>"
        "<li><code>discrepancy_stats.parquet</code>: per field and pair of sources, "
        "how often the sources agree on a journal.</li>"
        f"<li><code>discrepancy_records.parquet</code>: {rows['discrepancy_records']:,} "
        "journal fields on which the sources disagree, each checked against the "
        "stored source records.</li>"
        f"<li><code>{manifest['kbart']['file']}</code>: the journal list as a KBART "
        "title list (NISO RP-9-2026).</li>"
        f"{mapper_file}"
        "<li><code>manifest.json</code>: row counts, SHA-256 checksums, column types, "
        "and the date each table's sources were last updated.</li>"
        "<li><code>deletions.json</code>: the keys removed since the previous "
        "version.</li></ul>"
        "<p>Licence: CC BY-SA 4.0, which follows from the DOAJ journal metadata "
        "licence. SCImago data is left out, because SCImago allows only "
        "non-commercial use.</p>"
        f'<p>Website: <a href="{SITE}">{SITE}</a>. Source code: '
        f'<a href="{REPO}">{REPO}</a>.</p>'
    )
    return {
        "upload_type": "dataset",
        "title": "Open Journal Browser NL: journals, open access deals, and works",
        "description": description,
        "creators": [
            {
                "name": "Mok, Samuel",
                "affiliation": "University of Twente",
                "orcid": "0000-0003-0975-5189",
            }
        ],
        "access_right": "open",
        "license": "cc-by-sa-4.0",
        "version": date,
        "publication_date": date,
        "keywords": ["open access", "journals", "open access agreements", "KBART"],
        "related_identifiers": [{"identifier": REPO, "relation": "isCompiledBy"}],
    }


def _latest(root: Path) -> str:
    dates = sorted(p.name for p in root.iterdir() if p.is_dir() and DUMP_DATE.match(p.name))
    if not dates:
        raise SystemExit(f"no dated dump directory under {root}")
    return dates[-1]


async def publish(
    client: ZenodoClient, dump: Path, state: dict[str, Any], *, draft_only: bool
) -> dict[str, Any] | None:
    """Upload ``dump`` as the next version; return its state entry, or
    None when ``draft_only`` left an unpublished draft."""
    manifest = json.loads((dump / "manifest.json").read_text(encoding="utf-8"))
    files = sorted(p for p in dump.iterdir() if p.is_file())
    previous = state.get("deposition_id")
    if previous is None:
        draft = await client.depositions.create()
    else:
        draft = await client.depositions.new_version(previous)
    draft_id = draft.id
    if draft_id is None:
        raise RuntimeError("Zenodo answered a draft without an id")
    try:
        for old in draft.files:
            if old.id is not None:
                await client.depositions.delete_file(draft_id, old.id)
        for path in files:
            await client.depositions.upload_file(draft_id, path)
            logger.info("uploaded %s (%s bytes)", path.name, f"{path.stat().st_size:,}")
        await client.depositions.update(draft_id, metadata(dump.name, manifest))
        if draft_only:
            logger.info("draft ready, not published: %s", draft.links.get("html"))
            return None
        done = await client.depositions.publish(draft_id)
    except BaseException:
        await client.depositions.delete(draft_id)
        raise
    return {"id": done.id, "doi": done.doi, "concept_doi": done.conceptdoi}


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dumps", default=None, help="dump root (default <landing_dir>/dumps)")
    parser.add_argument("--date", default=None, help="dump to publish (default the latest)")
    parser.add_argument("--draft", action="store_true", help="upload but do not publish")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    settings = get_settings()
    if not (settings.zenodo_client_id and settings.zenodo_client_secret):
        raise SystemExit("JB_ZENODO_CLIENT_ID and JB_ZENODO_CLIENT_SECRET must be set")
    root = Path(args.dumps) if args.dumps else Path(settings.landing_dir) / "dumps"
    date = args.date or _latest(root)
    state_path = root / "zenodo.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    if date in state.get("versions", {}):
        logger.info("%s is already published: %s", date, state["versions"][date]["doi"])
        return 0

    async with ZenodoClient(
        oauth_client_id=settings.zenodo_client_id,
        oauth_client_secret=settings.zenodo_client_secret,
    ) as client:
        entry = await publish(client, root / date, state, draft_only=args.draft)
    if entry is None:
        return 0
    state["deposition_id"] = entry["id"]
    state["concept_doi"] = entry["concept_doi"]
    state.setdefault("versions", {})[date] = {"id": entry["id"], "doi": entry["doi"]}
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    logger.info("published %s as %s (concept %s)", date, entry["doi"], entry["concept_doi"])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
