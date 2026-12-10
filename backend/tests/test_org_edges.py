"""Regression tests for curated org_edges loading and cycle/ambiguity guards."""

from pathlib import Path

import pytest
import yaml
from jobs.apply_org_edges import load_edges

from conftest import requires_db
from journal_browser.harvest.common import HarvestDataError
from journal_browser.harvest.org_edges import apply_portal_tree, curated_unit
from journal_browser.ingest import IngestSession
from journal_browser.models import PureOrg

EEMCS = "Faculty of Electrical Engineering, Mathematics and Computer Science"


@requires_db
async def test_org_edges_rejects_self_loop_and_duplicate_units(
    db, institution_factory, tmp_path: Path
):
    inst = await institution_factory(code="ut", name="University of Twente")
    db.add_all(
        [
            PureOrg(institution_id=inst.id, uuid="fac-a", name=EEMCS),
            PureOrg(institution_id=inst.id, uuid="sor-uuid", name="Stochastic Operations Research"),
        ]
    )
    await db.flush()
    cycle_stats = await apply_portal_tree(
        db,
        inst,
        [curated_unit("Stochastic Operations Research", "Stochastic Operations Research")],
        IngestSession(db),
        store_payloads=False,
    )
    assert cycle_stats["cycle_skipped"] == 1
    assert cycle_stats["edges_added"] == 0
    with pytest.raises(HarvestDataError, match="duplicate unit entry"):
        await apply_portal_tree(
            db,
            inst,
            [
                curated_unit("Stochastic Operations Research", EEMCS),
                curated_unit("Stochastic Operations Research", EEMCS),
            ],
            IngestSession(db),
            store_payloads=False,
        )
    bad_path = tmp_path / "dup.yaml"
    bad_path.write_text(
        yaml.safe_dump([{"unit": "A", "parent": "B"}, {"unit": "a", "parent": "C"}])
    )
    with pytest.raises(HarvestDataError, match="duplicate unit"):
        load_edges(bad_path)


@requires_db
async def test_org_edges_ambiguous_unit_omits_parent_uuid_hint(db, institution_factory):
    inst = await institution_factory(code="ut", name="University of Twente")
    db.add_all(
        [
            PureOrg(institution_id=inst.id, uuid="fac-a", name=EEMCS),
            PureOrg(institution_id=inst.id, uuid="dup-1", name="Applied Mathematics"),
            PureOrg(institution_id=inst.id, uuid="dup-2", name="Applied Mathematics"),
        ]
    )
    await db.flush()
    with pytest.raises(HarvestDataError) as excinfo:
        await apply_portal_tree(
            db,
            inst,
            [curated_unit("Applied Mathematics", EEMCS)],
            IngestSession(db),
            store_payloads=False,
        )
    assert "matches 2 org rows" in str(excinfo.value)
    assert "parent_uuid" not in str(excinfo.value)
