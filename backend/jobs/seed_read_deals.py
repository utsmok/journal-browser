"""Seed read deals for one institution from a YAML file.

Usage: uv run python -m jobs.seed_read_deals
Usage: uv run python -m jobs.seed_read_deals --dry-run
Usage: uv run python -m jobs.seed_read_deals --project
Usage: uv run python -m jobs.seed_read_deals --file path/to/deals.yaml

The file (default backend/data/read_deals/ut.yaml) names the institution
by code and lists its read deals with their match rules. The job upserts
by (institution, key), replaces every seeded deal's rules wholesale,
deletes the institution's read deals whose key is no longer in the file,
and validates every rule: a malformed rule fails the run naming the deal
key; a rule whose source or publisher id matches no cited work only
warns. The job never reprojects facts on its own — pass --project to
call harvest.cited_works.project afterwards (facts and rollup must be
rebuilt for new rules to reach the dashboard).
"""

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.logging_setup import configure_logging
from journal_browser.models import (
    READ_DEAL_EVIDENCE,
    READ_DEAL_KINDS,
    READ_RULE_TYPES,
    CitedWork,
    Deal,
    Institution,
    ReadDeal,
    ReadDealRule,
)
from journal_browser.queries import bump_cache_epoch

logger = logging.getLogger("journal_browser.jobs.seed_read_deals")

#: Default seed file, relative to the backend directory.
DEFAULT_FILE = Path(__file__).resolve().parents[1] / "data" / "read_deals" / "ut.yaml"

_RULE_FIELDS = ("source_types", "from_year", "to_year", "note")
_DEAL_FIELDS = (
    "name",
    "publisher_name",
    "platform_url",
    "kind",
    "deal_id",
    "start_year",
    "end_year",
    "evidence",
    "evidence_note",
    "summary",
)


def load_spec(path: Path) -> dict[str, Any]:
    """Parse one seed YAML file."""
    with path.open("rb") as fh:
        spec = yaml.safe_load(fh)
    if (
        not isinstance(spec, dict)
        or "institution" not in spec
        or not isinstance(spec.get("deals"), list)
    ):
        raise ValueError(f"{path}: expected 'institution' and a 'deals' list")
    return spec


def _warn(msg: str) -> list[str]:
    logger.warning("read_deals: %s", msg)
    return [msg]


async def validate_rules(spec: dict[str, Any], session: Any) -> list[str]:
    """Every deal carries well-formed rules with known kinds; unknown
    source/publisher ids (no cited work would ever match them) are
    collected as warnings. Failures raise naming the deal key."""
    warnings: list[str] = []
    keys: set[str] = set()
    for deal in spec["deals"]:
        key = deal.get("key")
        if not key or not isinstance(key, str):
            raise ValueError(f"deal without a key: {deal!r}")
        if key in keys:
            raise ValueError(f"{key}: duplicate key in the seed file")
        keys.add(key)
        missing = [f for f in ("name", "kind", "evidence") if not deal.get(f)]
        if missing:
            raise ValueError(f"{key}: missing fields {missing}")
        if deal["kind"] not in READ_DEAL_KINDS:
            raise ValueError(f"{key}: kind must be one of {READ_DEAL_KINDS}")
        if deal["evidence"] not in READ_DEAL_EVIDENCE:
            raise ValueError(f"{key}: evidence must be one of {READ_DEAL_EVIDENCE}")
        rules = deal.get("rules") or []
        if deal["kind"] == "read_publish" and deal.get("deal_id") is None:
            raise ValueError(f"{key}: read_publish needs a deal_id")
        if deal["kind"] == "read_only" and deal.get("deal_id") is not None:
            raise ValueError(f"{key}: read_only must not carry a deal_id")
        for rule in rules:
            rtype = rule.get("type")
            if rtype not in READ_RULE_TYPES:
                raise ValueError(f"{key}: rule type must be one of {READ_RULE_TYPES}")
            if rtype != "deal_journals" and not rule.get("value"):
                raise ValueError(f"{key}: {rtype} rule without a value")
            if rtype == "deal_journals" and rule.get("value"):
                raise ValueError(f"{key}: deal_journals rule must not carry a value")
            if rtype == "source" and (sid := rule.get("value")) is not None:
                if not sid.startswith("S"):
                    raise ValueError(f"{key}: source value {sid!r} is not a bare S-id")
                known = await session.scalar(
                    select(CitedWork.w_id).where(CitedWork.source_id == sid).limit(1)
                )
                if known is None:
                    warnings += _warn(f"{key}: source {sid} matches no cited_works row")
            if rtype == "publisher" and (pid := rule.get("value")) is not None:
                if not pid.startswith("P"):
                    raise ValueError(f"{key}: publisher value {pid!r} is not a bare P-id")
                known = (
                    await session.execute(
                        select(CitedWork.w_id)
                        .where(CitedWork.publisher_lineage.contains([pid]))
                        .limit(1)
                    )
                ).scalar()
                if known is None:
                    warnings += _warn(f"{key}: publisher {pid} matches no cited_works row")
            unknown = set(rule) - {"type", "value", *_RULE_FIELDS}
            if unknown:
                raise ValueError(f"{key}: unknown rule fields {sorted(unknown)}")
        unknown = set(deal) - {"key", "rules", *_DEAL_FIELDS}
        if unknown:
            raise ValueError(f"{key}: unknown deal fields {sorted(unknown)}")
    return warnings


def _rule_rows(deal_id: int, rules: list[dict[str, Any]]) -> list[ReadDealRule]:
    return [
        ReadDealRule(
            read_deal_id=deal_id,
            rule_type=rule["type"],
            value=rule.get("value"),
            source_types=rule.get("source_types"),
            from_year=rule.get("from_year"),
            to_year=rule.get("to_year"),
            note=rule.get("note"),
        )
        for rule in rules
    ]


async def seed_read_deals(
    session: Any, spec: dict[str, Any], *, dry_run: bool = False
) -> dict[str, Any]:
    """Upsert every deal in `spec` for its institution, replace rules
    wholesale, and delete deals whose key vanished. Returns per-deal
    summary lines for the caller to print. Commits unless `dry_run`."""
    code = spec["institution"]
    institution = (
        await session.scalars(select(Institution).where(Institution.code == code))
    ).first()
    if institution is None:
        raise ValueError(f"unknown institution code: {code!r}")

    warnings = await validate_rules(spec, session)
    known_deal_ids = {row[0] for row in await session.execute(select(Deal.id))}
    for deal in spec["deals"]:
        if deal.get("deal_id") is not None and deal["deal_id"] not in known_deal_ids:
            warnings += _warn(f"{deal['key']}: deal_id {deal['deal_id']} is not a live deal")

    existing = {
        rd.key: rd
        for rd in (
            await session.scalars(select(ReadDeal).where(ReadDeal.institution_id == institution.id))
        ).all()
    }
    kept: list[str] = []
    lines: list[str] = []
    for deal in spec["deals"]:
        row = existing.get(deal["key"])
        created = row is None
        if row is None:
            row = ReadDeal(institution_id=institution.id, key=deal["key"])
            session.add(row)
        for field in _DEAL_FIELDS:
            setattr(row, field, deal.get(field))
        await session.flush()
        await session.execute(delete(ReadDealRule).where(ReadDealRule.read_deal_id == row.id))
        rules = _rule_rows(row.id, deal.get("rules") or [])
        session.add_all(rules)
        kept.append(deal["key"])
        lines.append(
            f"  {row.key}  {row.name}  {row.kind}  rules={len(rules)}"
            f"{' (new)' if created else ' (updated)'}"
        )

    removed = sorted(set(existing) - set(kept))
    if removed:
        await session.execute(
            delete(ReadDeal).where(
                ReadDeal.institution_id == institution.id, ReadDeal.key.in_(removed)
            )
        )
    if not dry_run:
        # The /deals Read tab caches per cache epoch; bump it so renamed
        # or re-described agreements show without a reprojection.
        await bump_cache_epoch(session)
        await session.commit()
    else:
        await session.rollback()
    return {
        "institution": code,
        "kept": len(kept),
        "removed": removed,
        "warnings": warnings,
        "lines": lines,
    }


async def main(file: str, dry_run: bool, project: bool) -> None:
    configure_logging()
    spec = load_spec(Path(file))
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            stats = await seed_read_deals(session, spec, dry_run=dry_run)
            print(
                f"read deals for {stats['institution']}: "
                f"{stats['kept']} kept, {len(stats['removed'])} removed"
            )
            for line in stats["lines"]:
                print(line)
            for removed in stats["removed"]:
                print(f"  removed: {removed}")
            for warning in stats["warnings"]:
                print(f"  warning: {warning}")
            if dry_run:
                print("dry run: nothing written")
                return
            if project:
                institution = await resolve_institution(session, stats["institution"])
                counts = await _project_step(session, institution)
                print(f"projected facts: {counts}")
    finally:
        await engine.dispose()


async def _project_step(session: Any, institution: Any) -> dict[str, int]:
    """Named step wrapper so a projection failure names its step."""
    from journal_browser.harvest import cited_works

    try:
        return await cited_works.project(session, institution)
    except Exception as exc:
        raise RuntimeError(f"seed_read_deals project: {exc}") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_FILE), help="seed YAML path")
    parser.add_argument("--dry-run", action="store_true", help="validate and print, write nothing")
    parser.add_argument("--project", action="store_true", help="reproject facts after seeding")
    args = parser.parse_args()
    asyncio.run(main(args.file, args.dry_run, args.project))
