from typing import Any

from sqlalchemy import and_, case, exists, func, or_, select, text

from ...models import Journal, JournalApcAggregate
from ...vocab import OaType

APC_EXISTS = exists(
    select(1).where(
        JournalApcAggregate.issn_l == Journal.issn_l,
        JournalApcAggregate.paid_count > 0,
    )
)
#: OpenAlex "fully open access" venue flag, an OA-evidence source beside
#: DOAJ membership (2026-10-27): OpenAlex misses DOAJ membership for real
#: OA journals (e.g. MDPI Water), which used to fall through to
#: "subscription".
_OA_EVIDENCE = or_(
    Journal.is_in_doaj.is_(True),
    Journal.is_oa.is_(True),
    Journal.doaj_in_doaj.is_(True),
)
#: Charge evidence for the gold split. The DOAJ/OpenAlex cascade this used
#: to hand-roll is bibliocanon's venue fusion since 2026-12-11: journals.
#: fused_has_apc carries the DOAJ charge declaration through the library's
#: authority rules and fused_oa_model is the library's diamond/gold/open
#: model (harvest/venue_fusion.py stamps both). What stays local is the
#: evidence bibliocanon does not model: OpenAPC rows and the paid mean,
#: whose payments override a DOAJ no-fee claim (owner decision, the APC
#: docs), and an OpenAlex list price, which defers to DOAJ: a DOAJ
#: no-fee declaration beats any OpenAlex price (adopted 2026-12-11 with
#: the switch to bibliocanon's venue fusion, the venue-model trial's only
#: policy disagreement).
#: doaj_has_apc True stays as a pre-fusion fallback for rows the fusion
#: job has not stamped yet.
_OPENAPC_CHARGED = or_(APC_EXISTS, Journal.latest_apc_euro.is_not(None))
_OPENALEX_PRICE = and_(
    func.jsonb_typeof(Journal.apc_prices) == "array",
    func.jsonb_path_exists(Journal.apc_prices, text("'$[*] ? (@.price > 0)'::jsonpath")),
)
_DOAJ_NOT_FREE = Journal.fused_has_apc.is_not(False)
_CHARGED = or_(
    Journal.fused_has_apc.is_(True),
    _OPENAPC_CHARGED,
    and_(_OPENALEX_PRICE, _DOAJ_NOT_FREE),
    Journal.doaj_has_apc.is_(True),
)
#: DOAJ-listed with an explicit no-APC declaration: diamond, per DOAJ
#: canon. The fusion job encodes the same rule into fused_oa_model; the
#: raw columns are the pre-fusion fallback.
_DOAJ_DIAMOND = and_(Journal.doaj_in_doaj.is_(True), Journal.doaj_has_apc.is_(False))
#: bibliocanon's fused model: diamond when DOAJ declares no charges, gold
#: when a source states them, open when a source says OA without a model.
_FUSED_DIAMOND = Journal.fused_oa_model == "diamond"
_FUSED_GOLD = Journal.fused_oa_model == "gold"
#: OpenAIRE isInDiamondJournal on any of the journal's works (denormalized
#: to journal_flags.openaire_diamond, harvest/denorm.py): the second
#: no-fee source beside DOAJ (2026-11-13). It says how the publication was
#: published, not that our journal is open access: OpenAIRE files a merged
#: record under the journal of its newest version, which can be another
#: journal (one Lecture Notes in Computer Science chapter, also published
#: in a diamond journal, labelled the paid book series diamond). So it
#: only counts for a venue that _OA_EVIDENCE already calls open access
#: (owner decision 2026-12-10).
#: Venue color observed from recent works (harvest/journal_oa.py) when the
#: only evidence is the bare is_oa flag; bronze/closed/green stay NULL
#: (no OA color) so the case falls through to deal/subscription instead of
#: an overeager diamond (owner decision 2026-10-27).
_OBSERVED = case(
    (
        Journal.oa_status_observed.in_((OaType.GOLD, OaType.DIAMOND, OaType.HYBRID)),
        Journal.oa_status_observed,
    ),
    else_=None,
)


#: Per-journal OA type (owner-approved 2026-10-28; supersedes 2026-10-23).
#: bibliocanon's venue fusion (harvest/venue_fusion.py) decides diamond
#: and gold from the stored DOAJ and OpenAlex records: DOAJ is the charge
#: canon, and its no-fee declaration beats an OpenAlex list price. What
#: stays local: OpenAIRE isInDiamondJournal (journal_flags.
#: openaire_diamond) as the second no-fee source, for OA venues only; the
#: works-observed color; the deal-based hybrid split; "generic" for an OA
#: venue with no model evidence at all. Per-work oa_status outside the
#: sample is deliberately unused.
def oa_type_case(deal_covered: Any, openaire_diamond: Any) -> Any:
    return case(
        (or_(_FUSED_GOLD, and_(_OA_EVIDENCE, _CHARGED)), OaType.GOLD),
        (
            or_(_FUSED_DIAMOND, _DOAJ_DIAMOND, and_(_OA_EVIDENCE, openaire_diamond.is_(True))),
            OaType.DIAMOND,
        ),
        (_OBSERVED.is_not(None), _OBSERVED),
        (deal_covered.is_(True), OaType.HYBRID),
        (_OA_EVIDENCE, OaType.GENERIC),
        else_=OaType.SUBSCRIPTION,
    ).label("oa_type")


#: Journal OA-type vocabulary (the OA_TYPE values); the oa_type facet
#: multi-selects these with OR semantics.
OA_TYPES = tuple(OaType)


def has_positive_openalex_price(apc_prices: Any) -> bool:
    """True when `apc_prices` holds at least one entry with a positive price."""
    if not isinstance(apc_prices, list):
        return False
    return any(
        isinstance(entry, dict)
        and isinstance(entry.get("price"), (int, float))
        and not isinstance(entry.get("price"), bool)
        and entry["price"] > 0
        for entry in apc_prices
    )


def oa_type_value(
    is_in_doaj: bool | None,
    is_oa: bool | None,
    openapc_charges: bool,
    has_openalex_price: bool,
    deal_covered: bool,
    observed: str | None = None,
    doaj_in_doaj: bool | None = None,
    doaj_has_apc: bool | None = None,
    openaire_diamond: bool = False,
    fused_oa_model: str | None = None,
    fused_has_apc: bool | None = None,
) -> str:
    """Python mirror of the OA_TYPE SQL case, for the detail endpoint.
    openapc_charges is the paid-evidence override bibliocanon does not
    model; an OpenAlex list price (has_openalex_price) defers to a DOAJ
    no-fee declaration through fused_has_apc. openaire_diamond is the
    second no-fee source beside the DOAJ declaration, and only for a
    venue with OA evidence."""
    oa_evidence = bool(is_in_doaj) or bool(is_oa) or bool(doaj_in_doaj)
    if fused_oa_model == "gold" or (
        oa_evidence
        and (
            openapc_charges
            or doaj_has_apc is True
            or (has_openalex_price and fused_has_apc is not False)
        )
    ):
        return OaType.GOLD
    if (
        fused_oa_model == "diamond"
        or (doaj_in_doaj and doaj_has_apc is False)
        or (oa_evidence and openaire_diamond)
    ):
        return OaType.DIAMOND
    if observed in (OaType.GOLD, OaType.DIAMOND, OaType.HYBRID):
        return OaType(observed)
    if deal_covered:
        return OaType.HYBRID
    if oa_evidence:
        return OaType.GENERIC
    return OaType.SUBSCRIPTION
