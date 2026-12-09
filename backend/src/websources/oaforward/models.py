"""The facts OA Forward publishes, typed (web-sources plan 3.2).

``AgreementPage`` is one fetched agreement page. The registry rows stay
plain dicts on purpose: ``parse_registry`` moved unchanged from the
harvest (web-sources plan 6.2) and its dicts are the stored vocabulary
(``source_records`` payloads and Deal columns are built from them), so a
dataclass here would only fork the field list.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AgreementPage:
    """One fetched agreement page. ``url`` is the page's public address
    (the registry's "Link to agreement page"), stored in the deal
    provenance whichever route answered. ``kind`` records the route:
    "rest" (WordPress REST JSON, landed as ``agreement-json``) or "html"
    (the fallback public page, landed as ``agreement``). ``html`` is the
    markup both routes carry — REST gives ``content.rendered`` — and is
    what ``parse_agreement_page`` reads."""

    esac_id: str
    url: str
    kind: str
    html: str
