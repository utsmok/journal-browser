"""people.utwente.nl page parsers: bytes to values, no I/O.

Moved from ``journal_browser.harvest.people_utwente`` in stage 4 of
docs/plans/web-sources-apis.md; the functions return the same plain
dicts with the stored field vocabulary, which is what makes the replay
parity over the saved pages exact (web-sources plan 4.2 kind 4).
Fetching lives in :mod:`websources.peopleutwente.client`.

Drift (web-sources plan 4.1): a profile page without its
``h1.pageheader__title`` raises :class:`SourceChangedError` — the header
is the canonical name, and its loss would silently corrupt the stored
names. A non-empty SearchPersons fragment without person tiles raises
too; a real directory miss is the empty fragment (verified live on
2026-12-09: ``totalcount 0`` answers ``resultshtml ''``). Facts the
pages may legitimately omit — email, portal link, faculty row, photo —
come back as ``None``; a tile without title text is skipped.

Match keys are not computed here: ``name_clean`` and ``common_name``
feed the harvest's name gating and are derived with
``journal_browser.harvest.name_keys``, which this package must not
import (web-sources plan 3.2). The parsers return the raw page facts;
the harvest adds the keys.
"""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from ..core import SourceChangedError
from .models import PersonOrg, PersonProfile, PersonTile

#: Root of people.utwente.nl: person pages, photos and the JSON-RPC
#: endpoint all hang off it. Same value as journal_browser.config's
#: PEOPLE_BASE_URL; this package reads no settings (web-sources 3.3).
PEOPLE_BASE_URL = "https://people.utwente.nl/"

#: The public Pure portal; relative ``/en/persons/`` links on a profile
#: page resolve against it.
RESEARCH_PORTAL_URL = "https://research.utwente.nl"

#: Faculty abbreviations the org linklist uses to tag the faculty row
#: (the same five the directory itself distinguishes).
FACULTY_ABBS = frozenset({"BMS", "ET", "EEMCS", "ITC", "TNW"})


def _soup(html: str) -> BeautifulSoup:
    """html.parser (pure Python) — NOT lxml: libxml2 has native
    crash/hang bug classes on malformed pages (ea-cli 2026-09-12)."""
    return BeautifulSoup(html, "html.parser")


def parse_tiles(results_html: str) -> list[PersonTile]:
    """Every person tile of a SearchPersons results fragment, document
    order (≤10): name, slug, url, photo_url, org_abbrs (the tile's org
    abbreviation lines). A directory miss is the empty fragment → ``[]``."""
    soup = _soup(results_html)
    tiles: list[PersonTile] = []
    for tile in soup.find_all("div", class_="ut-person-tile")[:10]:
        if not isinstance(tile, Tag):
            continue
        title_el = tile.find("h3", class_="ut-person-tile__title")
        if not title_el or not isinstance(title_el, Tag):
            continue
        raw_name = title_el.get_text(strip=True)
        if not raw_name:
            continue
        slug = tile.get("data-link")
        if not slug:
            continue
        photo_el = tile.find("img", class_="ut-person-tile__image")
        photo_src = photo_el.get("src") if isinstance(photo_el, Tag) else None
        org_abbrs = tuple(
            line.strip()
            for org_el in tile.find_all(class_="ut-person-tile__orgs")
            for line in org_el.get_text().splitlines()
            if line.strip()
        )
        tiles.append(
            PersonTile(
                name=raw_name,
                slug=str(slug),
                url=urljoin(PEOPLE_BASE_URL, str(slug)),
                photo_url=urljoin(PEOPLE_BASE_URL, str(photo_src)) if photo_src else None,
                org_abbrs=org_abbrs,
            )
        )
    if not tiles and results_html.strip():
        raise SourceChangedError(
            "people.utwente.nl results fragment has no person tiles (format change?)"
        )
    return tiles


def parse_profile(html: str, tile: PersonTile | Mapping[str, Any]) -> PersonProfile:
    """Scrape one profile page into a typed :class:`PersonProfile`:
    canonical name (h1 + common-name suffix), mailto email, org linklist
    (faculty row first), portal person URL, photo url (tile fallback)."""
    soup = _soup(html)

    header = soup.find("h1", class_="pageheader__title")
    if not isinstance(header, Tag):
        raise SourceChangedError(
            "people.utwente.nl profile page has no pageheader title (format change?)"
        )
    # Title + common-name suffix are separate spans; join with space
    # ("dr. J.J. de Jong (Jan)", not "de Jong(Jan)").
    canonical = " ".join(part.strip() for part in header.stripped_strings) or None

    email = None
    for a in soup.find_all("a"):
        href = a.get("href") or ""
        if str(href).startswith("mailto:"):
            email = str(href).removeprefix("mailto:").strip() or None
            break

    orgs: list[PersonOrg] = []
    faculty_abbr = None
    containers = soup.find_all(class_="widget-linklist--smallicons")
    if containers:
        for a_tag in containers[0].find_all("a"):
            text_el = a_tag.find(class_="widget-linklist__text")
            text_content = (
                text_el.get_text(" ", strip=True) if text_el else a_tag.get_text(" ", strip=True)
            )
            if not text_content:
                continue
            # Only org rows link to utwente.nl unit pages; the mailto /
            # research-portal / scholar / linkedin / vcard rows don't.
            href = str(a_tag.get("href") or "")
            parsed = urlparse(href)
            is_org_link = parsed.hostname in ("www.utwente.nl", "utwente.nl") or (
                parsed.hostname == "people.utwente.nl" and parsed.path.startswith("/orgs/")
            )
            if not is_org_link:
                continue
            match = re.fullmatch(r"(.*?)\s*\(([^()]+)\)", text_content)
            name, abbr = (match.group(1).strip(), match.group(2)) if match else (text_content, None)
            entry = PersonOrg(name=name, abbr=abbr)
            if abbr in FACULTY_ABBS:
                faculty_abbr = abbr
                orgs.insert(0, entry)
            else:
                orgs.append(entry)

    portal_url = None
    for a in soup.find_all("a"):
        href = str(a.get("href") or "")
        if "/en/persons/" in href and "research.utwente.nl" in href:
            portal_url = href if href.startswith("http") else urljoin(RESEARCH_PORTAL_URL, href)
            break

    tile_slug = tile.slug if isinstance(tile, PersonTile) else str(tile["slug"])
    tile_name = tile.name if isinstance(tile, PersonTile) else tile.get("name")
    tile_photo = tile.photo_url if isinstance(tile, PersonTile) else tile.get("photo_url")

    return PersonProfile(
        slug=tile_slug,
        canonical_name=canonical or tile_name,
        email=email,
        orgs=tuple(orgs),
        faculty_abbr=faculty_abbr,
        portal_person_url=portal_url,
        photo_url=tile_photo,
    )


def portal_uuid(portal_person_url: str | None) -> str | None:
    """The pure uuid inside a portal profile URL, or None."""
    if not portal_person_url:
        return None
    tail = portal_person_url.rstrip("/").rsplit("/", 1)[-1]
    return tail or None


def sniff_image(data: bytes) -> str | None:
    """Media type for PNG/JPEG/AVIF magic bytes, else None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None
