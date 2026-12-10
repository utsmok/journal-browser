"""The landed ECB rates zip: currency prefers it, else the bundled table.

jobs/fetch_ecb_rates.py lands eurofxref-hist.zip (harvest/ecb_rates.py);
currency.py must read the newest landed copy through
CurrencyConverter(currency_file=...) and fall back to the table bundled
in the currencyconverter wheel when nothing is landed (fresh install,
tests offline). The fixture quotes USD at 2.0 per EUR, so
year_rate("USD") is 0.5 — about half the bundled table's ~0.92 — and a
test can tell the two tables apart.
"""

import os
import shutil
import zipfile
from pathlib import Path

import pytest

from conftest import requires_db
from journal_browser import currency
from journal_browser.config import get_settings, reset_settings_cache

FIXTURE_ZIP = Path(__file__).resolve().parent / "fixtures" / "eurofxref-hist.zip"

#: The fixture's one fixing (2026-01-02, currency units per 1 EUR) as
#: currency.year_rate reports it: EUR units per 1 currency. The row is the
#: only one in the file, so every Jan 1 lies outside the bounds and
#: fallback_on_wrong_date returns exactly this rate, whatever the year.
FIXTURE_RATES = {"USD": 0.5, "JPY": 0.0025}


@pytest.fixture(autouse=True)
def cold_landing(tmp_path, monkeypatch):
    """A throwaway landing dir and cold module caches: the converter loads
    once per process, so one test's landing must not leak into the next
    (and neither must the checkout's landing dir leak in)."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path / "landing"))
    reset_settings_cache()
    currency._converter = None
    currency._converter_year = None
    currency._init_failed = False
    currency._rates.clear()
    yield
    reset_settings_cache()


def _rates_dir() -> Path:
    return Path(get_settings().landing_dir) / currency.ECB_SOURCE / currency.ECB_ENTITY


def _land(name: str, zip_path: Path = FIXTURE_ZIP, mtime: int | None = None) -> Path:
    """Copy a zip into the landing store under a content-addressed name,
    as ingest.store_raw_file would."""
    landing = _rates_dir()
    landing.mkdir(parents=True, exist_ok=True)
    path = landing / name
    shutil.copy(zip_path, path)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _write_zip(path: Path, usd_per_eur: str) -> None:
    """A one-currency history zip in the ECB CSV layout."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("eurofxref-hist.csv", f"Date,USD\n2026-01-02,{usd_per_eur}\n")


def test_the_landed_zip_converts_at_its_own_rates():
    _land("a" * 64 + ".zip")
    assert currency.year_rate("USD") == pytest.approx(FIXTURE_RATES["USD"])
    assert currency.year_rate("JPY") == pytest.approx(FIXTURE_RATES["JPY"])
    assert currency.to_eur(100, "USD") == ("EUR", 50.0)
    # EUR needs no table on either path.
    assert currency.year_rate("EUR") == 1.0


def test_the_newest_landed_zip_wins(tmp_path):
    """store_raw_file touches a re-fetched file, so the newest mtime is the
    newest copy. The names sort the opposite way, so a lookup by name
    would pick the stale rate."""
    older = tmp_path / "older.zip"
    _write_zip(older, "1.0")
    _land("b" * 64 + ".zip", older, mtime=1_000_000)
    _land("a" * 64 + ".zip")  # landed last: the newest mtime, USD 2.0 per EUR
    assert currency.year_rate("USD") == pytest.approx(FIXTURE_RATES["USD"])


def test_without_a_landed_zip_the_bundled_table_stands_in():
    assert not _rates_dir().exists()
    usd = currency.year_rate("USD")
    # The bundled wheel table, not the fixture's 0.5.
    assert usd is not None and 0.8 < usd < 1.3
    assert currency.to_eur(1000, "USD") == ("EUR", round(1000 * usd, 2))
    # Neither table quotes a non-ECB currency: conversion stays off.
    assert currency.year_rate("XXX") is None
    assert currency.to_eur(120000, "XXX") == ("XXX", 120000)


def test_corrupt_landed_zip_falls_back_to_bundled_table(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip at all")
    _land("c" * 64 + ".zip", bad)
    usd = currency.year_rate("USD")
    assert usd is not None and 0.8 < usd < 1.3


@requires_db
async def test_corrupt_download_rejected_before_landing(db, monkeypatch):
    from journal_browser.harvest import ecb_rates
    from journal_browser.harvest.common import HarvestDataError

    class FakeHttp:
        async def download(self, url, dest):
            Path(dest).write_bytes(b"corrupt html error page")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(ecb_rates, "_download_client", lambda retries=3: FakeHttp())
    with pytest.raises(HarvestDataError, match="invalid zip payload"):
        await ecb_rates.fetch_ecb_rates(db)
    assert not _rates_dir().exists() or not list(_rates_dir().iterdir())
