"""Pure OAI-PMH transport on bibliofabric (0.15).

The HTTP client is `bibliofabric.BaseApiClient`: it retries GETs on
429/500/502/503/504 and on network errors (``MAX_HTTP_ATTEMPTS`` attempts in
total; a server-sent Retry-After is honored exactly, the exponential backoff
is capped at ``MAX_RETRY_WAIT``), maps error statuses to typed exceptions,
and its Limiter spaces measured request starts — every attempt, retries
included — at ``1 / pacer.min_interval`` requests per second, so the >=1 s
pacing of ``settings.pure_oai_min_spacing`` holds. The OAI-PMH envelope
helpers (the ``<error>`` element and the resumption token) come from
``bibliofabric.oai``; the records themselves stay raw ``<record>`` elements,
which ``xmlrecords`` parses downstream.
"""

import logging
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator

from bibliofabric import BaseApiClient, BaseApiSettings, decode_xml

# Private helpers: bibliofabric has no public page iteration with raw
# records yet (utsmok/bibliofabric#22); the <0.16 pin keeps them stable.
from bibliofabric.oai import _container, _error, _resumption_token

from ..common import _polite_user_agent

logger = logging.getLogger(__name__)

SOURCE = "pure"
OAI_NS = "http://www.openarchives.org/OAI/2.0/"
DC_NS = "http://purl.org/dc/elements/1.1/"
DCT_NS = "http://purl.org/dc/terms/"

DEFAULT_YEAR_SET = "publications:year{year}"
CRIS_PUBLICATIONS_SET = "openaire_cris_publications"
PREFIX_DC = "oai_dc"
PREFIX_CERIF = "oai_cerif_openaire"

# badResumptionToken => restart the whole set from scratch, at most this often.
MAX_TOKEN_RESTARTS = 2
# bibliofabric counts retries after the first attempt, so MAX_HTTP_ATTEMPTS
# is the total attempt count per request, as the hand-rolled transport had it.
MAX_HTTP_ATTEMPTS = 5
HTTP_TIMEOUT_S = 120.0
MAX_RETRY_WAIT_S = 60.0


class PureOaiError(RuntimeError):
    """OAI-PMH protocol error (the <error code="..."> element) or parse failure."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"OAI-PMH error {code}" + (f": {message}" if message else ""))
        self.code = code


def oai_tag(local: str) -> str:
    return f"{{{OAI_NS}}}{local}"


class Pacer:
    """The harvest's pacing knob (`pure_oai_min_spacing`). `_oai_pages`
    turns `min_interval` into the bibliofabric client's request rate
    (`_oai_client`); the client's Limiter spaces the request starts."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval


def _oai_client(min_interval: float) -> BaseApiClient:
    """The bibliofabric client for one resumption chain.

    Every request is absolute (the institution's `pure_oai_base_url`), so the
    base URL is never used; tests swap this factory to inject a client with a
    mocked transport. A non-positive interval means unpaced, like `Pacer(0)`
    did.
    """
    return BaseApiClient(
        base_url="https://localhost.invalid",
        settings=BaseApiSettings(
            timeout=HTTP_TIMEOUT_S,
            max_retries=MAX_HTTP_ATTEMPTS - 1,
            max_retry_wait=MAX_RETRY_WAIT_S,
            max_requests_per_second=1.0 / min_interval if min_interval > 0 else None,
            max_concurrency=1,
            follow_redirects=True,
            user_agent=_polite_user_agent(),
        ),
    )


def _token_attrs(container: ET.Element) -> dict[str, str]:
    """resumptionToken @cursor/@completeListSize progress attributes, if any.

    Values stay strings (the consumer probes `.isdigit()`); non-numeric
    attributes are dropped, like the old raw read plus the consumer's probe.
    """
    token = _resumption_token(container)
    if token is None:
        return {}
    attrs: dict[str, str] = {}
    if token.cursor is not None:
        attrs["cursor"] = str(token.cursor)
    if token.complete_list_size is not None:
        attrs["complete_list_size"] = str(token.complete_list_size)
    return attrs


async def _oai_pages(
    base_url: str,
    verb: str,
    base_params: dict[str, str],
    item_local: str,
    pacer: Pacer,
) -> AsyncIterator[tuple[list[ET.Element], dict[str, str]]]:
    """Yield (page of <item_local> elements, token progress attrs) across
    the resumption chain of one request.

    An OAI-PMH error (except noRecordsMatch) raises PureOaiError; the caller
    decides whether to restart (badResumptionToken). Transport failures
    surface as bibliofabric exceptions after the client's retries are spent.
    """
    async with _oai_client(pacer.min_interval) as client:
        token: str | None = None
        while True:
            params: dict[str, str] = (
                {"verb": verb, "resumptionToken": token} if token else {"verb": verb, **base_params}
            )
            root = decode_xml(
                await client.request(
                    "GET",
                    base_url,
                    params=params,
                    headers={"Accept": "application/xml, text/xml;q=0.9, */*;q=0.1"},
                )
            )
            error = _error(root)
            if error is not None:
                if error.code == "noRecordsMatch":
                    return
                raise PureOaiError(error.code or "unknown", error.message)
            container = _container(root, verb)
            yield root.findall(f".//{oai_tag(item_local)}"), _token_attrs(container)
            next_token = _resumption_token(container)
            next_token_str = (next_token.token or None) if next_token is not None else None
            if not next_token_str or next_token_str == token:
                return
            token = next_token_str
