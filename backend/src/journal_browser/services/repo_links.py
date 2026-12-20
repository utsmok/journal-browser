"""Green-route repository names -> jisc_repositories urls and re3data facts.

Route payloads carry short repository names ("RePEc", "arXiv") while the
canon table keeps full display names ("RePEc: Research Papers in
Economics"). The canon list is static between harvests, so it is loaded
once per process and shared by every journal-detail request.
"""

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import JiscRepository

# Public re3data registry page of one repository record.
RE3DATA_URL = "https://www.re3data.org/repository/{id}"

# (display name, url, re3data facts payload or None) in canon id order;
# None until the first request.
_canon: list[tuple[str, str, dict[str, Any] | None]] | None = None


def reset_canon_cache() -> None:
    """Forget the process-level canon list (test fixture hook: every test
    runs against its own throwaway database)."""
    global _canon
    _canon = None


def _squash(name: str) -> str:
    """Normalized-equality key: lowercase, punctuation and whitespace dropped."""
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _word_needle(name: str) -> str:
    """Regex matching the full route name as contiguous words (no touching
    alphanumerics): 'repec' matches 'RePEc: Research Papers in Economics',
    never 'RePEcHub'. Empty for punctuation-only names."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    if not words:
        return ""
    return r"(?<![a-z0-9])" + r"\s+".join(map(re.escape, words)) + r"(?![a-z0-9])"


def match_repositories(names: Iterable[str], canon: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Route repository name -> canon url. Exact normalized-equality wins;
    otherwise the first canon name (table id order) containing the full
    route name as a word. Unmatched names are simply absent."""
    exact: dict[str, str] = {}
    lower: list[tuple[str, str]] = []
    for display, url in canon:
        exact.setdefault(_squash(display), url)
        lower.append((display.lower(), url))
    links: dict[str, str] = {}
    for name in names:
        url = exact.get(_squash(name))
        if url is None:
            needle = _word_needle(name)
            if needle:
                url = next((u for low, u in lower if re.search(needle, low)), None)
        if url:
            links[name] = url
    return links


def _facts_payload(
    re3data_id: str | None,
    certificates: Any,
    pid_systems: Any,
    licenses: Any,
) -> dict[str, Any] | None:
    """Panel facts payload for one canon row; None without a re3data match
    (re3data_repositories.py fills the columns)."""
    if re3data_id is None:
        return None
    return {
        "re3data_url": RE3DATA_URL.format(id=re3data_id),
        "certificates": [
            cert["name"]
            for cert in (certificates or [])
            if isinstance(cert, dict) and _named(cert.get("name"))
        ],
        "pid_systems": [str(pid) for pid in (pid_systems or []) if _named(pid)],
        "licenses": [str(license) for license in (licenses or []) if _named(license)],
    }


def _named(value: Any) -> bool:
    """re3data's "other" and "none" vocabulary entries tell a reader nothing."""
    return bool(value) and str(value).casefold() not in ("other", "none")


async def _canon_list(session: AsyncSession) -> list[tuple[str, str, dict[str, Any] | None]]:
    global _canon
    if _canon is None:
        rows = (
            await session.execute(
                select(
                    JiscRepository.name,
                    JiscRepository.url,
                    JiscRepository.re3data_id,
                    JiscRepository.re3data_certificates,
                    JiscRepository.re3data_pid_systems,
                    JiscRepository.re3data_licenses,
                )
                .where(JiscRepository.name.is_not(None), JiscRepository.url.is_not(None))
                .order_by(JiscRepository.id)
            )
        ).all()
        _canon = [
            (
                row.name,
                row.url,
                _facts_payload(
                    row.re3data_id,
                    row.re3data_certificates,
                    row.re3data_pid_systems,
                    row.re3data_licenses,
                ),
            )
            for row in rows
        ]
    return _canon


async def repository_links(session: AsyncSession, names: Iterable[str]) -> dict[str, str]:
    """Match against jisc_repositories (cached canon list; static between
    harvests)."""
    canon = await _canon_list(session)
    return match_repositories(names, [(name, url) for name, url, _ in canon])


async def repository_facts(
    session: AsyncSession, names: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """Matched repository name -> its re3data facts; same matching as
    repository_links, so every key is a linked name. Repositories without a
    re3data match are absent."""
    canon = await _canon_list(session)
    by_url = {url: facts for _, url, facts in canon if facts is not None}
    links = match_repositories(names, [(name, url) for name, url, _ in canon])
    return {name: by_url[url] for name, url in links.items() if url in by_url}
