"""JUFO + HK-dir channel levels: register parsing and the journals stamp.

The registers are read from local stand-ins shaped like the bibliofabric
wire formats (the massa dump zip and the kanalregister bulk CSV), so no
test touches the network."""

import csv
import json
import zipfile
from pathlib import Path

import pytest
from bibliofabric.jufo.models import Channel
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest.channel_levels import (
    apply_channel_levels,
    hkdir_levels,
    jufo_levels,
)
from journal_browser.harvest.common import HarvestDataError
from journal_browser.ingest import IngestSession
from journal_browser.models import HarvestRun, IssnMap, Journal, SourceRecord


def jufo_channel(jufo_id: str, level: int, history: str | None) -> Channel:
    """A massa dump record as bibliofabric's model, minimally filled."""
    return Channel(
        jufo_id=jufo_id,
        level=level,
        name="Test Journal",
        type="Lehti/sarja",
        jufo_history=history,
    )


#: DBH table 851 columns in the order the bulk-csv answers them (the real
#: header carries every Nivå year back to 2004; four cover the rule).
HKDIR_COLUMNS = [
    "Tidsskrift id",
    "Original tittel",
    "Sist endret",
    "Internasjonal tittel",
    "Aktiv",
    "Print ISSN",
    "Online ISSN",
    "Open Access",
    "NPI Fagfelt",
    "NPI Fagområde",
    "Nivå 2027",
    "Nivå 2026",
    "Nivå 2025",
    "Nivå 2024",
    "Forlag id",
    "Etablert år",
    "Nedlagt år",
    "Forlag",
    "Utgiver",
    "Utgiverland",
    "Språk",
    "Konferanserapport",
    "Url",
]


def _write_jufo_dump(path, records: list[dict]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("massa.json", json.dumps(records))


def _hkdir_row(**overrides) -> list[str]:
    row = dict.fromkeys(HKDIR_COLUMNS, "")
    row.update(
        {
            "Original tittel": "T",
            "Sist endret": "09-Oct-2026 13:50:46",
            "Internasjonal tittel": "T",
            "Aktiv": "1",
            "Etablert år": "1930",
            "Utgiver": "Publisher",
        }
    )
    row.update(overrides)
    return [row[name] for name in HKDIR_COLUMNS]


def test_jufo_levels_parses_level_history_and_issns(tmp_path):
    dump = tmp_path / "massa.json.zip"
    _write_jufo_dump(
        dump,
        [
            {
                "Jufo_ID": "55377",
                "Level": "2",
                "Name": "Nature",
                "Type": "Lehti/sarja",
                "ISSNL": "0028-0836",
                "ISSN1": "0028-0836",
                "ISSN2": "1476-4687",
                "Jufo_history": "2024:2;2023:2;2022:1",
            },
            {
                # No history: the level year stays None.
                "Jufo_ID": "51171",
                "Level": "1",
                "Name": "Annales",
                "Type": "Lehti/sarja",
                "ISSNL": "0003-4436",
            },
            {
                # Unlevelled channel: left out entirely.
                "Jufo_ID": "1",
                "Level": "",
                "Name": "Not levelled",
                "Type": "Lehti/sarja",
                "ISSNL": "1111-1111",
            },
        ],
    )
    levels = jufo_levels(dump)
    nature = levels["0028-0836"]
    assert nature == levels["1476-4687"]  # every variant ISSN keys the channel
    assert nature.jufo_id == "55377"
    assert nature.level == 2
    assert max(nature.level_history) == 2024
    annales = levels["0003-4436"]
    assert annales.level == 1
    assert not annales.level_history
    assert "1111-1111" not in levels


def test_hkdir_levels_takes_the_newest_nonempty_level(tmp_path):
    path = tmp_path / "hkdir_851.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HKDIR_COLUMNS)
        # Current level 1 (2026): the empty 2027 cell and the older 0 are
        # not the current level.
        writer.writerow(
            _hkdir_row(
                **{
                    "Tidsskrift id": "481232",
                    "Print ISSN": "2332-3205",
                    "Online ISSN": "2332-3213",
                    "Nivå 2027": "",
                    "Nivå 2026": "1",
                    "Nivå 2025": "1",
                    "Nivå 2024": "0",
                }
            )
        )
        # No level at all: left out.
        writer.writerow(_hkdir_row(**{"Tidsskrift id": "481233", "Print ISSN": "2333-3205"}))
        # An X level is kept verbatim.
        writer.writerow(
            _hkdir_row(
                **{
                    "Tidsskrift id": "481234",
                    "Print ISSN": "2334-3205",
                    "Nivå 2027": "",
                    "Nivå 2026": "X",
                    "Nivå 2025": "1",
                }
            )
        )
    levels = hkdir_levels(path)
    assert levels["2332-3205"] == ("1", 2026, "481232")
    assert levels["2332-3213"] == ("1", 2026, "481232")
    assert levels["2334-3205"] == ("X", 2026, "481234")
    assert "2333-3205" not in levels


@requires_db
async def test_apply_channel_levels_stamps_and_replaces(db):
    db.add_all(
        [
            IssnMap(issn="0028-0836", issn_l="0028-0836", source="test"),
            IssnMap(issn="1476-4687", issn_l="0028-0836", source="test"),
            IssnMap(issn="2332-3205", issn_l="0028-0836", source="test"),
            journal_factory("0028-0836"),
            journal_factory("9999-9991"),
        ]
    )
    await db.commit()
    ingest = IngestSession(db)
    ingest.run_id = await ingest.start_run("channel_levels", "journal", "test", {})

    jufo: dict[str, Channel] = {"0028-0836": jufo_channel("55377", 2, "2024:2")}
    hkdir: dict[str, tuple[str, int | None, str | None]] = {"2332-3205": ("1", 2026, "481232")}
    stats = await apply_channel_levels(db, jufo, hkdir, ingest)
    await db.commit()
    assert stats["matched"] == 1
    journal = await db.get(Journal, "0028-0836")
    assert journal.jufo_level == 2
    assert journal.jufo_level_year == 2024
    assert journal.jufo_id == "55377"
    assert journal.hkdir_level == "1"
    assert journal.hkdir_level_year == 2026
    assert journal.hkdir_id == "481232"
    # The JUFO Channel landed as a fusion payload under the ISSN-L.
    payloads = await db.scalars(
        select(SourceRecord).where(
            SourceRecord.source == "jufo", SourceRecord.entity_type == "journal"
        )
    )
    landed = payloads.one()
    assert landed.source_pk == "0028-0836"
    assert Channel.model_validate(landed.payload).jufo_id == "55377"

    # Full replace: a journal the registers no longer list loses its levels,
    # and a never-matched journal keeps None.
    stats = await apply_channel_levels(
        db, {"0003-4436": jufo_channel("51171", 1, None)}, {}, ingest
    )
    await db.commit()
    assert stats["matched"] == 0
    db.expire_all()  # the Core update bypassed the session's identity map
    journal = await db.get(Journal, "0028-0836")
    assert (journal.jufo_level, journal.jufo_id, journal.hkdir_level) == (None, None, None)
    assert (await db.get(Journal, "9999-9991")).jufo_level is None


async def test_apply_channel_levels_refuses_empty_registers(db):
    ingest = IngestSession(db)
    ingest.run_id = 1
    with pytest.raises(HarvestDataError):
        await apply_channel_levels(db, {}, {}, ingest)


@requires_db
async def test_refresh_channel_levels_lands_and_registers_the_files(db, monkeypatch):
    """The two register downloads land content-addressed via store_raw_file
    and are registered in raw_files (they were previously written to fixed
    landing paths nobody recorded)."""
    from journal_browser.harvest import channel_levels as cl
    from journal_browser.models import RawFile

    db.add_all(
        [
            IssnMap(issn="0028-0836", issn_l="0028-0836", source="test"),
            journal_factory("0028-0836"),
        ]
    )
    await db.commit()

    async def _fake_jufo(dest, mailto):
        _write_jufo_dump(
            dest,
            [
                {
                    "Jufo_ID": "55377",
                    "Level": "2",
                    "Name": "Nature",
                    "Type": "Lehti/sarja",
                    "ISSNL": "0028-0836",
                }
            ],
        )

    async def _fake_hkdir(dest, mailto):
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(HKDIR_COLUMNS)
            writer.writerow(
                _hkdir_row(
                    **{
                        "Tidsskrift id": "481232",
                        "Print ISSN": "2332-3205",
                        "Nivå 2026": "1",
                    }
                )
            )

    monkeypatch.setattr(cl, "_download_jufo", _fake_jufo)
    monkeypatch.setattr(cl, "_download_hkdir", _fake_hkdir)
    stats = await cl.refresh_channel_levels(db)
    await db.commit()

    assert stats["matched"] == 1
    journal = await db.get(Journal, "0028-0836")
    assert journal.jufo_level == 2
    files = (
        (
            await db.execute(
                select(RawFile).where(RawFile.source == "channel_levels").order_by(RawFile.id)
            )
        )
        .scalars()
        .all()
    )
    assert [(f.entity_type, f.source_pk, f.url) for f in files] == [
        ("jufo_dump", "massa", cl.JUFO_URL),
        ("hkdir_journals", "851", cl.HKDIR_URL),
    ]
    for f in files:
        assert Path(f.path).exists()
    run = (
        await db.execute(
            select(HarvestRun).where(
                HarvestRun.source == "channel_levels", HarvestRun.status == "completed"
            )
        )
    ).scalar_one()
    assert run.stats["matched"] == 1
