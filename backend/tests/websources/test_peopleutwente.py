"""peopleutwente tests: fixture parses of the saved people.utwente.nl
pages against the pre-move parser's captured values (``expected.json``,
the replay-parity reference for the stage-4 move), drift tests on the
required elements, holdouts, and the client functions over a fixture
httpx transport — no test touches the network (web-sources plan 4.2).

The pages were saved during the 2026-12-09 scan
(``.audit/2026-12-09-websources/PeopleUtwente``): three SearchPersons
fragments plus their RPC envelopes, the empty no-hit fragment, two
profile pages and two portraits. Every personal value (names, slugs,
emails, phone numbers, profile text, person and publication ids, photo
hashes and the portraits themselves) is replaced with fake values of the
same shape, so the pages exercise the parsers without storing anyone's
data. The match keys (``name_clean``,
``common_name``) stay harvest-side, so :func:`_with_match_keys` composes
them exactly as the harvest does — the composition is idempotent, which
is what lets the same assertions run against the pre-move module and
against ``websources.peopleutwente`` after the move.
"""

import json
from pathlib import Path

import httpx
import pytest

from journal_browser.config import PEOPLE_BASE_URL as CONFIG_PEOPLE_BASE_URL
from journal_browser.harvest.people_utwente import tile_clean_name, tile_common_name
from websources import retry as retry_module
from websources.core import AccessBlockedError, RateLimitedError, SourceChangedError
from websources.peopleutwente import (
    PEOPLE_BASE_URL,
    RPC_URL,
    PersonProfile,
    PersonTile,
    fetch_photo,
    fetch_profile,
    parse_profile,
    parse_tiles,
    portal_uuid,
    rpc_search,
    sniff_image,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "websources" / "peopleutwente"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text())
TILE_A = json.loads((FIXTURES / "example_tile.json").read_text())
TILE_H = json.loads((FIXTURES / "example_tile_holdout.json").read_text())
PORTRAIT = (FIXTURES / "portrait.bin").read_bytes()
PORTRAIT_HOLDOUT = (FIXTURES / "portrait_holdout.bin").read_bytes()


def _page(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _rpc(tag: str) -> dict:
    return json.loads((FIXTURES / f"search_{tag}.json").read_text())


def _with_match_keys(tiles: list[PersonTile]) -> list[dict]:
    """The harvest-side match keys over the page-fact tiles (and a no-op
    rewrite where the parser already filled them)."""
    out = []
    for tile in tiles:
        d = tile.to_dict()
        d["name_clean"] = tile_clean_name(tile.name)
        d["common_name"] = tile_common_name(tile.name)
        out.append(d)
    return out


def _full_tiles(html: str) -> list[dict]:
    return _with_match_keys(parse_tiles(html))


def _http(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ── fixture parses (kind 1): exact values captured from the pre-move parser ─


@pytest.mark.parametrize("tag", ["a", "b", "b2", "c"])
def test_parse_tiles_matches_pre_move_output(tag):
    assert _full_tiles(_page(f"results_{tag}")) == EXPECTED[f"parse_tiles/results_{tag}"]


def test_parse_tiles_miss_is_the_empty_fragment():
    assert parse_tiles("") == []


def test_parse_tiles_documented_fields():
    tiles = _full_tiles(_page("results_a"))
    assert len(tiles) == 10
    assert set(tiles[0]) == {
        "name",
        "name_clean",
        "common_name",
        "slug",
        "url",
        "photo_url",
        "org_abbrs",
    }
    assert tiles[0]["url"] == f"{PEOPLE_BASE_URL}{TILE_A['slug']}"
    assert tiles[0]["org_abbrs"] == ["ET-MS3-PE"]


def test_parse_profile_matches_pre_move_output():
    p1 = parse_profile(_page("profile"), TILE_A)
    p2 = parse_profile(_page("profile_holdout"), TILE_H)
    assert isinstance(p1, PersonProfile)
    assert p1.to_dict() == EXPECTED["parse_profile/profile"]
    assert p2.to_dict() == EXPECTED["parse_profile/profile_holdout"]


def test_parse_profile_fields():
    profile = parse_profile(_page("profile"), TILE_A)
    assert profile.slug == "j.j.devries"
    assert profile.canonical_name == "dr.ir. J.J. de Vries EngD (Jan)"
    assert profile.email == "j.j.devries@example.utwente.nl"
    # Faculty row first, then the plain linklist order.
    assert [o.to_dict() for o in profile.orgs] == [
        {"name": "Faculty of Engineering Technology", "abbr": "ET"},
        {"name": "Mechanics of Solids, Surfaces & Systems", "abbr": "ET-MS3"},
        {"name": "Precision Engineering", "abbr": "ET-MS3-PE"},
    ]
    assert profile.faculty_abbr == "ET"
    assert profile.portal_person_url == (
        "https://research.utwente.nl/en/persons/4b7e1d3a-9c2f-4a68-b5d0-8e1f2a3c4d5e"
    )
    assert profile.photo_url == TILE_A["photo_url"]


def test_parse_profile_holdout_fills_the_same_fields():
    """Holdout (kind 3): a second real profile page — no faculty row and
    no portal link on this one, both legitimate omissions."""
    profile = parse_profile(_page("profile_holdout"), TILE_H)
    assert profile.slug == "c.t.jansen"
    assert profile.canonical_name == "ing. C.T. Jansen (Cor)"
    assert profile.email == "c.t.jansen@example.utwente.nl"
    assert profile.faculty_abbr is None
    assert profile.portal_person_url is None
    assert [o.to_dict() for o in profile.orgs] == [
        {"name": "Library, ICT-Services & Archive", "abbr": "LISA"}
    ]
    assert profile.photo_url == TILE_H["photo_url"]


def test_portal_uuid():
    for url, uuid in EXPECTED["portal_uuid"].items():
        assert portal_uuid(None if url == "None" else url) == uuid


def test_sniff_image():
    for name, media_type in EXPECTED["sniff_image"].items():
        if name == "portrait.bin":
            assert sniff_image(PORTRAIT) == media_type == "image/avif"
        elif name == "portrait_holdout.bin":
            assert sniff_image(PORTRAIT_HOLDOUT) == media_type == "image/avif"
        elif name == "png":
            assert sniff_image(b"\x89PNG\r\n\x1a\n" + b"0" * 16) == media_type == "image/png"
        elif name == "jpeg":
            assert sniff_image(b"\xff\xd8\xff\xe0" + b"0" * 16) == media_type == "image/jpeg"
        elif name == "avif-min":
            assert sniff_image(b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00") == "image/avif"
        elif name == "avis":
            assert sniff_image(b"\x00\x00\x00\x18ftypavis\x00\x00\x00\x00") == "image/avif"
        elif name == "gif":
            assert sniff_image(b"GIF89a" + b"0" * 16) is None
        elif name == "empty":
            assert sniff_image(b"") is None
        elif name == "short":
            assert sniff_image(b"\x00\x00\x00ftyp") is None
        else:  # pragma: no cover - unexpected fixture key
            raise AssertionError(f"unexpected sniff fixture {name}")


def test_tile_name_keys_match_pre_move_output():
    for name, key in EXPECTED["tile_clean_name"].items():
        assert tile_clean_name(name) == key
    for name, common in EXPECTED["tile_common_name"].items():
        assert tile_common_name(name) == common


# ── the client functions over a fixture transport ───────────────────────────


async def test_rpc_search_sends_the_site_call_and_parses():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["accept"] = request.headers.get("accept")
        seen["user_agent"] = request.headers.get("user-agent")
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json=_rpc("a"))

    async with _http(handler) as client:
        tiles = await rpc_search(client, "jan de vries")
    assert seen["url"] == RPC_URL
    assert seen["accept"] == "application/json"
    assert seen["json"] == {
        "id": 1,
        "method": "SearchPersons",
        "params": [{"query": "jan de vries", "page": 0, "resultsperpage": 10, "langcode": "en"}],
    }
    assert isinstance(tiles[0], PersonTile)
    assert _with_match_keys(tiles) == EXPECTED["parse_tiles/results_a"]


async def test_rpc_search_miss_returns_empty():
    body = {"id": 1, "error": None, "result": {"options": {}, "resultshtml": "", "totalcount": 0}}
    async with _http(lambda request: httpx.Response(200, json=body)) as client:
        assert await rpc_search(client, "xqzzkwy") == []


async def test_rpc_search_shape_drift_raises():
    """A reshaped RPC answer must not look like a directory miss: the
    module raises SourceChangedError (the pre-move client logged a
    warning and returned [], which stored a 'missed' row)."""
    body = {"id": 1, "error": None, "result": {"options": {}, "totalcount": 0}}
    async with _http(lambda request: httpx.Response(200, json=body)) as client:
        with pytest.raises(SourceChangedError, match="shape changed"):
            await rpc_search(client, "jan de vries")


async def test_rpc_search_non_json_body_raises():
    body = b"<html>maintenance page</html>"
    async with _http(lambda request: httpx.Response(200, content=body)) as client:
        with pytest.raises(SourceChangedError, match="non-JSON"):
            await rpc_search(client, "jan de vries")


async def test_rpc_search_blocked_raises():
    async with _http(lambda request: httpx.Response(403, text="nope")) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await rpc_search(client, "jan de vries")


async def test_rpc_search_challenge_body_blocked_even_with_200():
    async with _http(lambda request: httpx.Response(200, text="Just a moment...")) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await rpc_search(client, "jan de vries")


async def test_fetch_profile_blocked_raises():
    async with _http(lambda request: httpx.Response(403, text="nope")) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await fetch_profile(client, TILE_A)


async def test_fetch_profile_challenge_body_blocked_even_with_200():
    async with _http(lambda request: httpx.Response(200, text="Just a moment...")) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await fetch_profile(client, TILE_A)


async def test_fetch_profile_drift_raises_on_missing_header():
    """The pageheader h1 is a required element: it is the canonical
    name, and its loss would silently corrupt the stored names."""
    html = _page("profile").replace("pageheader__title", "pageheader-rewritten")
    async with _http(lambda request: httpx.Response(200, text=html)) as client:
        with pytest.raises(SourceChangedError, match="pageheader"):
            await fetch_profile(client, TILE_A)


def test_parse_profile_drift_raises_on_missing_header():
    html = _page("profile").replace("pageheader__title", "pageheader-rewritten")
    with pytest.raises(SourceChangedError, match="pageheader"):
        parse_profile(html, TILE_A)


def test_parse_tiles_drift_raises_on_fragment_without_tiles():
    """A non-empty fragment without person tiles is a format change; a
    real miss is the empty fragment (test_parse_tiles_miss_is_the_empty_fragment)."""
    html = _page("results_a").replace("ut-person-tile", "ut-person-rewritten")
    with pytest.raises(SourceChangedError, match="no person tiles"):
        parse_tiles(html)
    assert parse_tiles("   \n  ") == []


def test_parse_tiles_optional_tile_fields_are_not_drift():
    """A tile whose photo or org lines are absent still parses; the
    required per-tile elements are the title and the data-link slug."""
    html = _page("results_a").replace("ut-person-tile__image", "ut-tile-rewritten")
    tiles = parse_tiles(html)
    assert len(tiles) == 10
    assert all(tile.photo_url is None for tile in tiles)


def test_module_base_url_matches_the_harvest_config():
    """The module's literal must not drift from journal_browser.config's
    (services/authors.py and the RPC route hang off the same root)."""
    assert PEOPLE_BASE_URL == CONFIG_PEOPLE_BASE_URL


async def test_rpc_search_server_error_is_soft():
    async with _http(lambda request: httpx.Response(500)) as client:
        assert await rpc_search(client, "jan de vries") == []


async def test_fetch_profile_parses_the_saved_page():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["accept"] = request.headers.get("accept")
        return httpx.Response(200, text=_page("profile"))

    async with _http(handler) as client:
        profile = await fetch_profile(client, TILE_A)
    assert seen["url"] == TILE_A["url"]
    assert seen["accept"] == "text/html"
    assert isinstance(profile, PersonProfile)
    assert profile.to_dict() == EXPECTED["parse_profile/profile"]


async def test_fetch_profile_http_error_is_soft():
    async with _http(lambda request: httpx.Response(404)) as client:
        assert await fetch_profile(client, TILE_A) is None


async def test_fetch_profile_transport_error_is_soft():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    async with _http(handler) as client:
        assert await fetch_profile(client, TILE_A) is None


async def test_fetch_photo_downloads_and_sniffs():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["user_agent"] = request.headers.get("user-agent")
        return httpx.Response(200, content=PORTRAIT)

    async with _http(handler) as client:
        photo = await fetch_photo(client, TILE_A["photo_url"])
    assert photo == (PORTRAIT, "image/avif")
    assert seen["url"] == TILE_A["photo_url"]
    assert seen["user_agent"].startswith("Mozilla/5.0")


async def test_fetch_photo_rejects_foreign_host_without_a_request():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may leave for a foreign host")

    async with _http(handler) as client:
        assert await fetch_photo(client, "https://example.com/x.avif") is None


async def test_fetch_photo_rejects_plain_http():
    async with _http(lambda request: httpx.Response(200, content=PORTRAIT)) as client:
        assert await fetch_photo(client, "http://people.utwente.nl/x.avif") is None


async def test_fetch_photo_rejects_oversize():
    big = b"\x89PNG\r\n\x1a\n" + b"0" * 1_000_001
    async with _http(lambda request: httpx.Response(200, content=big)) as client:
        assert await fetch_photo(client, TILE_A["photo_url"]) is None


async def test_fetch_photo_rejects_non_image():
    async with _http(
        lambda request: httpx.Response(200, content=b"<html>not an image</html>")
    ) as client:
        assert await fetch_photo(client, TILE_A["photo_url"]) is None


async def test_rpc_search_cf_mitigated_header_raises():
    async with _http(
        lambda request: httpx.Response(
            200, headers={"cf-mitigated": "challenge"}, text="<html>ok</html>"
        )
    ) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await rpc_search(client, "jan de vries")


async def test_fetch_profile_cf_mitigated_header_raises():
    async with _http(
        lambda request: httpx.Response(
            200, headers={"cf-mitigated": "challenge"}, text="<html>ok</html>"
        )
    ) as client:
        with pytest.raises(AccessBlockedError, match="blocked"):
            await fetch_profile(client, TILE_A)


async def test_fetch_photo_rejects_redirect_to_foreign_host():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "people.utwente.nl":
            return httpx.Response(302, headers={"location": "https://evil.example/portrait.avif"})
        return httpx.Response(200, content=PORTRAIT)

    async with _http(handler) as client:
        assert await fetch_photo(client, TILE_A["photo_url"]) is None


async def test_fetch_photo_holdout_sniffs_avif():
    async with _http(lambda request: httpx.Response(200, content=PORTRAIT_HOLDOUT)) as client:
        assert await fetch_photo(client, TILE_H["photo_url"]) == (PORTRAIT_HOLDOUT, "image/avif")


def _patch_retry_sleep(monkeypatch) -> list[float]:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(retry_module.asyncio, "sleep", fake_sleep)
    return sleeps


async def test_rpc_search_retries_429_and_5xx_then_succeeds(monkeypatch):
    sleeps = _patch_retry_sleep(monkeypatch)
    responses = [
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(503),
        httpx.Response(200, json=_rpc("a")),
    ]
    async with _http(lambda request: responses.pop(0)) as client:
        tiles = await rpc_search(client, "jan de vries")
    assert len(tiles) == 10
    assert sleeps == [3.0, 1.0]


async def test_rpc_search_exhausted_429_raises_rate_limited(monkeypatch):
    sleeps = _patch_retry_sleep(monkeypatch)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "4"})

    async with _http(handler) as client:
        with pytest.raises(RateLimitedError) as exc_info:
            await rpc_search(client, "jan de vries")
    assert exc_info.value.retry_after == 4.0
    assert calls == retry_module.DEFAULT_MAX_ATTEMPTS
    assert sleeps == [4.0, 4.0]


async def test_fetch_profile_retries_timeout_and_raises_on_exhausted_429(monkeypatch):
    sleeps = _patch_retry_sleep(monkeypatch)
    attempts = 0

    def flaky(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, text=_page("profile"))

    async with _http(flaky) as client:
        profile = await fetch_profile(client, TILE_A)
    assert profile is not None
    assert attempts == 2
    assert sleeps == [0.5]

    sleeps.clear()
    async with _http(lambda request: httpx.Response(429, headers={"Retry-After": "2"})) as client:
        with pytest.raises(RateLimitedError) as exc_info:
            await fetch_profile(client, TILE_A)
    assert exc_info.value.retry_after == 2.0
    assert sleeps == [2.0, 2.0]


async def test_fetch_photo_retries_429_and_raises_when_exhausted(monkeypatch):
    sleeps = _patch_retry_sleep(monkeypatch)
    responses = [
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(200, content=PORTRAIT),
    ]
    async with _http(lambda request: responses.pop(0)) as client:
        photo = await fetch_photo(client, TILE_A["photo_url"])
    assert photo == (PORTRAIT, "image/avif")
    assert sleeps == [1.0]

    sleeps.clear()
    async with _http(lambda request: httpx.Response(429, headers={"Retry-After": "5"})) as client:
        with pytest.raises(RateLimitedError) as exc_info:
            await fetch_photo(client, TILE_A["photo_url"])
    assert exc_info.value.retry_after == 5.0
    assert sleeps == [5.0, 5.0]
