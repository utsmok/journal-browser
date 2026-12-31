"""Pooled bibliofabric clients for the mapper.

One client per (source, credential): a browser key is pooled under its
hash (`keys.credential_id`), the server's keys under fixed ids. All
mapper clients share one SQLite HTTP cache at
``{landing_dir}/mapper/http-cache.sqlite`` (TTL = the 30-day freshness
window) and attach the request-log listener, so every call is priced and
counted. The pooled clients are injected into bibliocanon's Canon by
`works.make_canon`, so canon asks share the cache and the request log;
a source outside the pool falls back to bibliocanon's own client,
uncached, built from its usual environment.

Without a browser OpenAlex key the server key serves, up to
`mapper_server_budget_usd` per project per UTC day (`costs.spent_today`);
above that `openalex()` raises BudgetExceeded (the API answers 402
{"detail": "openalex_budget"}).
"""

import asyncio
import contextlib
import json
import logging
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker

from ...config import get_settings
from ...db import get_engine
from . import costs, requestlog
from .context import current_keys, current_project
from .keys import credential_id

logger = logging.getLogger(__name__)

#: Shared mapper HTTP cache TTL: the 30-day freshness window, so no
#: force-refresh path is needed.
CACHE_TTL_S = 30 * 24 * 3600


class BudgetExceeded(Exception):
    """The project drew its server-key OpenAlex budget for today."""


def _client_classes() -> dict[str, tuple[type, type[BaseModel]]]:
    """source -> (Client, Settings) for everything bibliofabric has."""
    from bibliofabric.core import CoreClient, CoreSettings
    from bibliofabric.crossref import CrossrefClient, CrossrefSettings
    from bibliofabric.datacite import DataCiteClient, DataCiteSettings
    from bibliofabric.dblp import DblpClient, DblpSettings
    from bibliofabric.europepmc import EuropePmcClient, EuropePmcSettings
    from bibliofabric.icite import ICiteClient, ICiteSettings
    from bibliofabric.mesh import MeshClient, MeshSettings
    from bibliofabric.ols import OlsClient, OlsSettings
    from bibliofabric.openaire import OpenAireClient, OpenAireSettings
    from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings
    from bibliofabric.opencitations import OpenCitationsClient, OpenCitationsSettings
    from bibliofabric.pubmed import PubmedClient, PubmedSettings
    from bibliofabric.pubtator import PubtatorClient, PubtatorSettings
    from bibliofabric.rxiv import RxivClient, RxivSettings
    from bibliofabric.semanticscholar import SemanticScholarClient, SemanticScholarSettings
    from bibliofabric.wikidata import WikidataClient, WikidataSettings
    from bibliofabric.zenodo import ZenodoClient, ZenodoSettings

    return {
        "openalex": (OpenAlexClient, OpenAlexSettings),
        "semanticscholar": (SemanticScholarClient, SemanticScholarSettings),
        "pubmed": (PubmedClient, PubmedSettings),
        "europepmc": (EuropePmcClient, EuropePmcSettings),
        "mesh": (MeshClient, MeshSettings),
        "ols": (OlsClient, OlsSettings),
        "pubtator": (PubtatorClient, PubtatorSettings),
        "crossref": (CrossrefClient, CrossrefSettings),
        "opencitations": (OpenCitationsClient, OpenCitationsSettings),
        "openaire": (OpenAireClient, OpenAireSettings),
        "core": (CoreClient, CoreSettings),
        "wikidata": (WikidataClient, WikidataSettings),
        "datacite": (DataCiteClient, DataCiteSettings),
        "icite": (ICiteClient, ICiteSettings),
        "rxiv": (RxivClient, RxivSettings),
        "dblp": (DblpClient, DblpSettings),
        "zenodo": (ZenodoClient, ZenodoSettings),
    }


_cache_dir: Path | None = None


def _mapper_dir() -> Path:
    """{landing_dir}/mapper, created on first use; the canon store and the
    HTTP cache both live here."""
    global _cache_dir
    if _cache_dir is None:
        path = Path(get_settings().landing_dir) / "mapper"
        path.mkdir(parents=True, exist_ok=True)
        _cache_dir = path
    return _cache_dir


def cache_path() -> str:
    return str(_mapper_dir() / "http-cache.sqlite")


def _cache_kwargs() -> dict[str, Any]:
    return {
        "cache_enabled": True,
        "cache_sqlite_path": cache_path(),
        "cache_ttl": CACHE_TTL_S,
        "shared_pacing": True,
        "timeout": 30.0,
    }


_SENSITIVE_PARAMS = {"api_key", "apikey", "api-key", "mailto", "access_token", "token"}


def _split_url(url: str) -> tuple[str, dict[str, Any]]:
    """(endpoint path, credential-free params) of one request URL."""
    parts = urlsplit(url)
    params: dict[str, Any] = {}
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        if name.lower() in _SENSITIVE_PARAMS:
            continue
        params[name] = value
    return (parts.path or "/", params)


def sanitize_url(url: str) -> str:
    """Credential-free URL for logs and cache debugging."""
    parts = urlsplit(url)
    kept = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if name.lower() not in _SENSITIVE_PARAMS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))


def _listener(source: str, credential: str) -> Any:
    """Sync response listener: enqueue one mapper_requests row. Never
    raises into the client. Cache hits send no request, so they reach no
    listener; add_cache_hit_listener covers them."""

    def _on_response(response: httpx.Response) -> None:
        request = response.request
        endpoint, params = _split_url(str(request.url))
        call_class, cost = costs.classify(source, request.method, str(request.url))
        body = None
        if request.method == "POST" and request.content:
            with contextlib.suppress(Exception):
                body = json.loads(request.content)
        requestlog.log_request(
            project_id=current_project.get(),
            source=source,
            method=request.method,
            endpoint=endpoint,
            params=params,
            status=response.status_code,
            call_class=call_class,
            cost_usd=cost,
            cache_hit=False,
            credential=credential,
            body=body,
        )

    return _on_response


#: Any visitor can send a distinct X-Mapper-Keys value per request and
#: each one builds a client of about 1 MB, so the pool is capped: a
#: credential beyond the cap evicts the least recently used client that
#: carries a browser key. One still in use closes when the request or job
#: that took it ends. The server's own clients (fixed ids) are never evicted.
POOL_CAP = 64
_SERVER_CREDENTIALS = frozenset(("server", "anonymous", "registered"))

#: (source, credential id) -> client, least recently used first.
_pool: dict[tuple[str, str], Any] = {}
#: Evicted clients a request or job still uses; closed when that ends.
_retired: dict[tuple[str, str], Any] = {}
#: Pool key -> the tasks that took the client and still run.
_users: dict[tuple[str, str], set[asyncio.Task[Any]]] = {}
#: contact_email (or None) that the current pool's clients were built with.
_pool_mailto: str | None = None
_pool_lock = asyncio.Lock()


def _detach_all_locked() -> list[Any]:
    """Empty the pool under ``_pool_lock``: return idle clients to close now
    and defer closing any client still held by an active task until its last
    user finishes."""
    to_close: list[Any] = []
    for key, client in list(_pool.items()):
        users = _users.pop(key, None)
        if users:
            pending = set(users)

            def _on_done(
                done_task: asyncio.Task[Any],
                _pending: set[asyncio.Task[Any]] = pending,
                _client: Any = client,
            ) -> None:
                _pending.discard(done_task)
                if not _pending:
                    asyncio.get_running_loop().create_task(_close(_client))

            for active in users:
                active.add_done_callback(_on_done)
        else:
            to_close.append(client)
    _pool.clear()
    return to_close


async def retire_pool() -> None:
    """Retire all pooled clients so the next request rebuilds them with fresh
    settings (for example after ``contact_email`` changes via admin settings).
    Idle clients close immediately; in-use clients close when their tasks end."""
    async with _pool_lock:
        to_close = _detach_all_locked()
    for client in to_close:
        await _close(client)


#: Sources whose credentials land under a non-default Settings field
#: (the rest take ``api_key``).
_KEY_FIELDS: dict[str, str] = {"zenodo": "api_token"}


async def _get(source: str, credential: str, api_key: str | None) -> Any:
    global _pool_mailto
    client_cls, settings_cls = _client_classes()[source]
    # Browser keys pool under their hash but log as 'user'
    # (ck_mapper_requests_credential); the hash never reaches the table.
    logged = credential if credential in _SERVER_CREDENTIALS else "user"
    task = asyncio.current_task()
    closing: list[Any] = []
    async with _pool_lock:
        # Read under the lock: a task that read the settings before an
        # admin change must not rebuild a retired pool with the old mailto.
        mailto = get_settings().contact_email or None
        if _pool and _pool_mailto != mailto:
            closing.extend(_detach_all_locked())
        _pool_mailto = mailto
        key = (source, credential)
        # Taken out and put back, so the end of the dict is the most recently used.
        client = _pool.pop(key, None)
        if client is None:
            kwargs = _cache_kwargs()
            # Only when set: an explicit None would also override a
            # bibliofabric env default such as CROSSREF_MAILTO.
            if mailto:
                kwargs["mailto"] = mailto
            if api_key:
                kwargs[_KEY_FIELDS.get(source, "api_key")] = api_key
            client = client_cls(settings_cls(**kwargs))
            client.add_response_listener(_listener(source, logged))
            client.add_cache_hit_listener(
                lambda _request: requestlog.log_request(
                    project_id=current_project.get(),
                    source=source,
                    method="GET",
                    endpoint=_split_url(str(_request.url))[0],
                    params={},
                    status=None,
                    call_class="other",
                    cost_usd=0.0,
                    cache_hit=True,
                    credential=logged,
                    body=None,
                )
            )
        _pool[key] = client
        # The task counts as a user until it ends: callers use the client
        # in the task that took it, or in subtasks that task waits for.
        if task is not None and task not in _users.get(key, ()):
            _users.setdefault(key, set()).add(task)
            task.add_done_callback(partial(_release, key))
        if len(_pool) > POOL_CAP:
            oldest = next((k for k in _pool if k[1] not in _SERVER_CREDENTIALS), None)
            if oldest is not None:
                evicted = _pool.pop(oldest)
                if _users.get(oldest):
                    _retired[oldest] = evicted
                else:
                    closing.append(evicted)
    # Closed outside the lock: the client is out of the pool, so nobody takes it again.
    for old_client in closing:
        await _close(old_client)
    return client


def _release(key: tuple[str, str], task: asyncio.Task[Any]) -> None:
    """The task that took the client ended; a retired client closes with
    its last user."""
    users = _users.get(key)
    if users is None:
        return
    users.discard(task)
    if users:
        return
    del _users[key]
    client = _retired.pop(key, None)
    if client is not None:
        asyncio.get_running_loop().create_task(_close(client))


async def _close(client: Any) -> None:
    with contextlib.suppress(Exception):
        await client.aclose()


async def _spent_today() -> float:
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        return await costs.spent_today(session, current_project.get() or "")


async def openalex(*, check_budget: bool = True) -> Any:
    """Pooled OpenAlex client for the caller's credential. Without a
    browser key the server key serves and the project's spent-today cost
    is checked first (BudgetExceeded above the daily budget)."""
    keys = current_keys.get()
    if keys.openalex:
        return await _get("openalex", credential_id(keys.openalex), keys.openalex)
    settings = get_settings()
    if not settings.openalex_api_key:
        # Anonymous OpenAlex: no key, no billing, nothing to check.
        return await _get("openalex", "anonymous", None)
    if check_budget:
        spent = await _spent_today()
        if spent > settings.mapper_server_budget_usd:
            raise BudgetExceeded(
                f"openalex server budget spent: ${spent:.4f} of "
                f"${settings.mapper_server_budget_usd:.2f} today"
            )
    return await _get("openalex", "server", settings.openalex_api_key)


async def _keyed(source: str, server_key: str | None = None) -> Any:
    """Sources that take an optional key: a browser key first, then the
    project's server key from settings, anonymous otherwise."""
    key = current_keys.get().source_key(source)
    if key:
        return await _get(source, credential_id(key), key)
    if server_key:
        return await _get(source, "server", server_key)
    return await _get(source, "anonymous", None)


async def semanticscholar() -> Any:
    return await _keyed("semanticscholar", get_settings().semanticscholar_api_key or None)


async def pubmed() -> Any:
    return await _keyed("pubmed", get_settings().pubmed_api_key or None)


async def opencitations() -> Any:
    return await _keyed("opencitations")


async def core() -> Any:
    return await _keyed("core")


async def europepmc() -> Any:
    return await _get("europepmc", "anonymous", None)


async def mesh() -> Any:
    return await _get("mesh", "anonymous", None)


async def crossref() -> Any:
    return await _get("crossref", "anonymous", None)


async def datacite() -> Any:
    return await _get("datacite", "anonymous", None)


async def icite() -> Any:
    """iCite (NIH): citation metrics for PubMed ids; free, no key."""
    return await _get("icite", "anonymous", None)


async def rxiv() -> Any:
    """bioRxiv/medRxiv preprint records; free, no key."""
    return await _get("rxiv", "anonymous", None)


async def dblp() -> Any:
    """dblp CS bibliography; free, no key."""
    return await _get("dblp", "anonymous", None)


async def zenodo() -> Any:
    token = get_settings().zenodo_api_token or None
    return await _get("zenodo", "server" if token else "anonymous", token)


async def wikidata() -> Any:
    return await _get("wikidata", "anonymous", None)


async def openaire() -> Any:
    """OpenAIRE always uses the server's registered client
    (OPENAIRE_CLIENT_ID / OPENAIRE_CLIENT_SECRET from the environment)."""
    return await _get("openaire", "registered", None)


async def pubtator() -> Any:
    return await _get("pubtator", "anonymous", None)


async def ols() -> Any:
    return await _get("ols", "anonymous", None)


async def close_all() -> None:
    """Close every pooled client and the request log (lifespan shutdown)."""
    await requestlog.stop()
    async with _pool_lock:
        clients = [*_pool.values(), *_retired.values()]
        _pool.clear()
        _retired.clear()
        _users.clear()
    for client in clients:
        await _close(client)


def pool_keys() -> list[tuple[str, str]]:
    """Current pool ids (tests; also a cheap health probe)."""
    return sorted(_pool)


def reset_pool() -> None:
    """Drop the pool without closing (test isolation only)."""
    global _pool_mailto
    _pool.clear()
    _retired.clear()
    _users.clear()
    _pool_mailto = None
