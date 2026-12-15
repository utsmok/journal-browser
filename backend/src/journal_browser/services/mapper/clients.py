"""Pooled bibliofabric clients for the mapper.

One client per (source, credential): a browser key is pooled under its
hash (`keys.credential_id`), the server's keys under fixed ids. All
mapper clients share one SQLite HTTP cache at
``{landing_dir}/mapper/http-cache.sqlite`` (TTL = the 30-day freshness
window) and attach the request-log listener, so every call is priced and
counted. bibliocanon builds its own clients per ask; `_bridge_cache_env`
points those at the same cache file through each settings class's env
prefix before the first mapper client exists.

Without a browser OpenAlex key the server key serves, up to
`mapper_server_budget_usd` per project per UTC day (`costs.spent_today`);
above that `openalex()` raises BudgetExceeded (the API answers 402
{"detail": "openalex_budget"}).

bibliofabric 0.18 has no `shared_pacing` settings field and no cache-hit
listener; the former is passed when the installed settings class grows
it (0.19), so all mapper users share one limiter per credential. The
PubTator and OLS clients do not exist in 0.18; their accessors raise
NotImplementedErrorPending until that release ships.
"""

import asyncio
import contextlib
import json
import logging
import os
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


class NotImplementedErrorPending(NotImplementedError):
    """A client bibliofabric does not ship yet (PubTator, OLS in 0.18)."""


def _client_classes() -> dict[str, tuple[type, type[BaseModel]]]:
    """source -> (Client, Settings) for everything bibliofabric has."""
    from bibliofabric.core import CoreClient, CoreSettings
    from bibliofabric.crossref import CrossrefClient, CrossrefSettings
    from bibliofabric.datacite import DataCiteClient, DataCiteSettings
    from bibliofabric.europepmc import EuropePmcClient, EuropePmcSettings
    from bibliofabric.icite import ICiteClient, ICiteSettings
    from bibliofabric.mesh import MeshClient, MeshSettings
    from bibliofabric.ols import OlsClient, OlsSettings
    from bibliofabric.openaire import OpenAireClient, OpenAireSettings
    from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings
    from bibliofabric.opencitations import OpenCitationsClient, OpenCitationsSettings
    from bibliofabric.pubmed import PubmedClient, PubmedSettings
    from bibliofabric.pubtator import PubtatorClient, PubtatorSettings
    from bibliofabric.semanticscholar import SemanticScholarClient, SemanticScholarSettings
    from bibliofabric.wikidata import WikidataClient, WikidataSettings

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
    }


_cache_dir: Path | None = None


def _mapper_dir() -> Path:
    """{landing_dir}/mapper, created on first use; the canon store and the
    HTTP cache both live here."""
    global _cache_dir
    if _cache_dir is None:
        path = Path(get_settings().landing_dir) / "mapper"
        path.mkdir(parents=True, exist_ok=True)
        # Set _cache_dir first: _bridge_cache_env reads cache_path(),
        # which comes back through here.
        _cache_dir = path
        _bridge_cache_env()
    return _cache_dir


def cache_path() -> str:
    return str(_mapper_dir() / "http-cache.sqlite")


def _bridge_cache_env() -> None:
    """Point bibliocanon's internally built clients at the shared mapper
    cache through their settings env prefix (explicit env still wins).
    bibliofabric clients read these once at construction."""
    try:
        specs = _client_classes()
    except ImportError:
        return
    for _source, (_client_cls, settings_cls) in specs.items():
        prefix = (settings_cls.model_config.get("env_prefix") or "").upper()
        if not prefix:
            continue
        os.environ.setdefault(f"{prefix}CACHE_SQLITE_PATH", cache_path())
        os.environ.setdefault(f"{prefix}CACHE_TTL", str(CACHE_TTL_S))


def _cache_kwargs(settings_cls: type[BaseModel]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "cache_enabled": True,
        "cache_sqlite_path": cache_path(),
        "cache_ttl": CACHE_TTL_S,
        "timeout": 30.0,
    }
    if "shared_pacing" in settings_cls.model_fields:
        kwargs["shared_pacing"] = True
    return kwargs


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
    listener; bibliofabric 0.19's add_cache_hit_listener covers them."""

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


_pool: dict[tuple[str, str], Any] = {}
_pool_lock = asyncio.Lock()


async def _get(source: str, credential: str, api_key: str | None) -> Any:
    specs = _client_classes()
    if source not in specs:
        raise NotImplementedErrorPending(f"no bibliofabric client for {source}")
    client_cls, settings_cls = specs[source]
    # Browser keys pool under their hash but log as 'user'
    # (ck_mapper_requests_credential); the hash never reaches the table.
    logged = credential if credential in ("server", "anonymous", "registered") else "user"
    async with _pool_lock:
        key = (source, credential)
        client = _pool.get(key)
        if client is None:
            kwargs = _cache_kwargs(settings_cls)
            if api_key:
                kwargs["api_key"] = api_key
            client = client_cls(settings_cls(**kwargs))
            client.add_response_listener(_listener(source, logged))
            if hasattr(client, "add_cache_hit_listener"):  # bibliofabric 0.19+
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
        return client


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


async def _keyed(source: str) -> Any:
    """Sources that take an optional browser key; anonymous otherwise."""
    key = current_keys.get().source_key(source)
    if key:
        return await _get(source, credential_id(key), key)
    return await _get(source, "anonymous", None)


async def semanticscholar() -> Any:
    return await _keyed("semanticscholar")


async def pubmed() -> Any:
    return await _keyed("pubmed")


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
    """Aclose every pooled client and the request log (lifespan shutdown)."""
    global _pool
    await requestlog.stop()
    async with _pool_lock:
        clients, _pool = list(_pool.values()), {}
    for client in clients:
        with contextlib.suppress(Exception):
            await client.aclose()


def pool_keys() -> list[tuple[str, str]]:
    """Current pool ids (tests; also a cheap health probe)."""
    return sorted(_pool)


def reset_pool() -> None:
    """Drop the pool without closing (test isolation only)."""
    _pool.clear()
