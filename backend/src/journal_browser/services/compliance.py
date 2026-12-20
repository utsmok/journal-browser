"""Local 4-route JCT-mirror OA compliance engine (JB-15).

Evaluates a journal against a funder's Open Policy Finder policy and the
institution's active agreements across the four JCT routes:

1. ``fully_oa``       — DOAJ-registered or fused gold/diamond journal.
2. ``ta``             — Active transformative agreement (ESAC/openaccess.nl + JCT sheets).
3. ``self_archiving`` — Open Policy Finder free repository sharing (paid/free kept
                        strictly apart; repository locations only; preprints separated
                        from AAM/VoR; known embargoes and licenses checked).
4. ``tj``             — Transformative Journals (retired by cOAlition S).

Settled rules (jb-15a, jb-15b, jb-15c):
- Taverne (Dutch Art. 25fa, 6-month embargo, view-only license) is NOT compliant
  with immediate-OA/open-license funder policies; shown only as an informational
  fallback.
- Rights Retention Strategy (RRS, immediate CC-BY on AAM, author-action-dependent)
  is shown distinctly as conditional / ``cannot tell`` naming the author action,
  never preferred over Gold/Diamond.
- Only immediate, openly licensed (e.g. CC-BY, CC-BY-SA, CC0) repository sharing
  of the original work/VoR counts as a full ``compliant`` self-archiving route.
- Deals: active, uncapped, funder-accepted deal -> ``compliant``; capped or
  corresponding-author-only -> ``cannot tell`` naming the condition; discount-only
  deals do NOT count.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Deal,
    DealInstitution,
    DealJournal,
    FunderComplianceAnswer,
    Institution,
    JiscFunder,
    Journal,
    JournalFlags,
)
from ..schemas import (
    ComplianceFallbackOut,
    ComplianceRouteKey,
    ComplianceRouteOut,
    ComplianceStatus,
    JournalComplianceResponse,
)
from ..vocab import REPOSITORY_LOCATIONS
from .funder_fit import (
    IMMEDIATE_WHEN,
    _archiving_policy,
    _permitted_embargo_months,
    _required_licenses,
    policy_structured,
)

#: Licenses that qualify as immediate open reuse licenses for full self-archiving compliance.
OPEN_LICENSES: frozenset[str] = frozenset(
    {
        "cc0",
        "cc_by",
        "cc_by_sa",
        "cc_public_domain",
        "open_government_licence",
    }
)

#: Priority funders persisted in funder_compliance_answers after each
#: harvest, in id order: 459 NWO, 763 European Commission [Horizon Europe],
#: 1389 European Research Council (Horizon Europe), 1397 ZonMw.
PRIORITY_FUNDER_IDS: tuple[int, ...] = (459, 763, 1389, 1397)

_DISCOUNT_RE = re.compile(r"\bdiscount\b", re.IGNORECASE)
_FREE_RE = re.compile(
    r"\b(without (?:any )?costs?|free of charge|no (?:publishing |apc )?costs?"
    r"|at no cost|cost free|free publishing)\b",
    re.IGNORECASE,
)
#: Rights-retention wording only. "Plan S" is deliberately not matched: a
#: neutral mention ("Plan S funded authors may ...") is not a rights-retention
#: demand, and no condition string in the live jisc_policies corpus mentions
#: "rights retention" or "RRS" at all (checked 2026-12-20).
_RRS_RE = re.compile(r"\brights?\s+retention\b|\brrs\b", re.IGNORECASE)

_UPSERT_CHUNK = 1_000


@dataclass(frozen=True)
class DealFact:
    """One active deal covering a journal for an institution."""

    id: int
    esac_id: str | None = None
    publisher_name: str | None = None
    status: str = "current"
    corresponding_authors_only: bool | None = None
    cap_text: str | None = None
    cap_numbers: dict[str, Any] | None = None
    summary: str | None = None
    conditions_text: str | None = None
    cap_reached: bool = False


@dataclass(frozen=True)
class ComplianceJournalInput:
    """All local facts needed to evaluate one (journal, institution) pair."""

    issn_l: str
    oa_type: str
    doaj_in_doaj: bool | None = None
    doaj_licenses: list[str] | None = None
    jisc_in_opf: bool | None = None
    jisc_oa_prohibited: bool | None = None
    jisc_policy: dict[str, Any] | None = None
    deals: tuple[DealFact, ...] = field(default_factory=tuple)


def is_discount_only_deal(deal: DealFact) -> bool:
    """True when a deal describes only a discount (no fee-free OA publishing)."""
    text = " ".join(part for part in (deal.summary, deal.conditions_text) if part)
    if not text or not _DISCOUNT_RE.search(text):
        return False
    return _FREE_RE.search(text) is None


def is_capped_deal(deal: DealFact) -> bool:
    """True when a deal declares a cap in cap_text or cap_numbers, or cap_reached is set."""
    if deal.cap_reached:
        return True
    if deal.cap_text and deal.cap_text.strip():
        return True
    return bool(deal.cap_numbers)


def _normalize_license_set(raw: list[str] | None) -> set[str]:
    if not raw:
        return set()
    out: set[str] = set()
    for item in raw:
        slug = str(item).strip().lower().replace("-", "_").replace(" ", "_")
        if slug:
            out.add(slug)
    return out


def _funder_requires_immediate(ap: dict[str, Any]) -> bool:
    when = ap.get("when")
    if isinstance(when, dict) and when.get("when") in IMMEDIATE_WHEN:
        return True
    max_emb = _permitted_embargo_months(ap)
    return max_emb == 0


def _evaluate_fully_oa(
    journal: ComplianceJournalInput,
    funder_licenses: set[str],
) -> ComplianceRouteOut:
    """Route 1: DOAJ-registered / fused fully OA journal (Gold or Diamond)."""
    if journal.oa_type in ("gold", "diamond"):
        doaj_lics = _normalize_license_set(journal.doaj_licenses)
        if funder_licenses and doaj_lics and not (doaj_lics & funder_licenses):
            req = ", ".join(sorted(funder_licenses))
            got = ", ".join(sorted(doaj_lics))
            return ComplianceRouteOut(
                route="fully_oa",
                label="Fully OA journal",
                status="cannot tell",
                reason=(
                    f"Fully OA ({journal.oa_type}) journal lists {got};"
                    f" confirm whether funder-accepted license ({req}) is available"
                ),
                missing_fact=f"License option matching {req}",
                author_action="Select a funder-accepted license at submission",
                source="doaj" if journal.doaj_in_doaj else "venue_fusion",
                details={"oa_type": journal.oa_type, "doaj_licenses": sorted(doaj_lics)},
            )
        label_type = "Diamond OA" if journal.oa_type == "diamond" else "Gold OA"
        source = "doaj" if journal.doaj_in_doaj else "venue_fusion"
        return ComplianceRouteOut(
            route="fully_oa",
            label="Fully OA journal",
            status="compliant",
            reason=f"{label_type} journal (DOAJ/fused fully OA)",
            source=source,
            details={"oa_type": journal.oa_type, "doaj_licenses": sorted(doaj_lics)},
        )
    return ComplianceRouteOut(
        route="fully_oa",
        label="Fully OA journal",
        status="non-compliant",
        reason=f"Journal is classified as {journal.oa_type}, not a fully OA (Gold/Diamond) journal",
        source="venue_fusion",
        details={"oa_type": journal.oa_type},
    )


def _evaluate_ta(journal: ComplianceJournalInput) -> ComplianceRouteOut:
    """Route 2: Transformative Agreement (ESAC/openaccess.nl + JCT sheets)."""
    active_deals = [d for d in journal.deals if d.status == "current"]
    if not active_deals:
        return ComplianceRouteOut(
            route="ta",
            label="Transformative agreement",
            status="non-compliant",
            reason="No active transformative agreement covers this journal for this institution",
            source="openaccess_nl+jct",
        )
    eligible = [d for d in active_deals if not is_discount_only_deal(d)]
    if not eligible:
        names = ", ".join(d.esac_id or d.publisher_name or f"deal #{d.id}" for d in active_deals)
        return ComplianceRouteOut(
            route="ta",
            label="Transformative agreement",
            status="non-compliant",
            reason=f"Discount-only deal ({names}) does not count as compliant OA coverage",
            source="openaccess_nl+jct",
            details={"discount_only_deal_ids": [d.id for d in active_deals]},
        )

    # Prefer the strongest active non-discount deal: uncapped & not CA-only first.
    best_deal: DealFact | None = None
    best_rank = 99
    best_outcome: tuple[ComplianceStatus, str, str | None, str | None] | None = None
    for deal in eligible:
        tag = deal.esac_id or deal.publisher_name or f"deal #{deal.id}"
        capped = is_capped_deal(deal)
        ca_only = deal.corresponding_authors_only is True
        if not capped and not ca_only:
            rank = 0
            outcome: tuple[ComplianceStatus, str, str | None, str | None] = (
                "compliant",
                f"Active, uncapped transformative agreement ({tag})",
                None,
                None,
            )
        elif deal.cap_reached:
            rank = 3
            outcome = (
                "cannot tell",
                f"Agreement ({tag}) has reached its article cap",
                "Remaining agreement quota or fallback route",
                "Confirm with the library whether quota remains before submitting",
            )
        elif capped and ca_only:
            rank = 2
            outcome = (
                "cannot tell",
                f"Agreement ({tag}) is capped and covers corresponding authors only",
                "Remaining cap quota and corresponding-author eligibility",
                "Confirm you are the corresponding author and quota remains",
            )
        elif capped:
            rank = 1
            outcome = (
                "cannot tell",
                f"Agreement ({tag}) has an article cap",
                "Remaining cap quota for this contract year",
                "Confirm with the library that the cap has not been reached",
            )
        else:
            rank = 1
            outcome = (
                "cannot tell",
                f"Agreement ({tag}) covers corresponding authors only",
                "Corresponding-author affiliation with this institution",
                "Confirm the corresponding author is affiliated with this institution",
            )
        if rank < best_rank:
            best_rank = rank
            best_deal = deal
            best_outcome = outcome

    assert best_deal is not None and best_outcome is not None
    status, reason, missing_fact, author_action = best_outcome
    return ComplianceRouteOut(
        route="ta",
        label="Transformative agreement",
        status=status,
        reason=reason,
        missing_fact=missing_fact,
        author_action=author_action,
        source="openaccess_nl+jct",
        details={
            "deal_id": best_deal.id,
            "esac_id": best_deal.esac_id,
            "capped": is_capped_deal(best_deal),
            "cap_reached": best_deal.cap_reached,
            "corresponding_authors_only": best_deal.corresponding_authors_only,
            # Honest limit: whether the funder accepts this deal's coverage is
            # not checked locally; the JCT /calculate prefill (JB-15 part 2)
            # cross-checks it.
            "funder_acceptance": "not checked locally",
        },
    )


def _extract_version_entries(policy: dict[str, Any] | None, version: str) -> list[dict[str, Any]]:
    """Return free (non-paid) repository entries for `version` without mixing paid routes."""
    if not isinstance(policy, dict):
        return []
    route = (policy.get("routes") or {}).get(version)
    if not isinstance(route, dict) or route.get("fee_only"):
        return []
    entries = route.get("entries")
    if isinstance(entries, list):
        return [
            e
            for e in entries
            if isinstance(e, dict)
            and e.get("additional_oa_fee") != "yes"
            and (
                e.get("repository_locations")
                or any(loc in REPOSITORY_LOCATIONS for loc in (e.get("locations") or []))
            )
        ]
    # Fallback for policies normalized before entries[] existed: avoid fee_only & non-repos.
    repo_locs = [loc for loc in (route.get("locations") or []) if loc in REPOSITORY_LOCATIONS]
    if not repo_locs:
        return []
    return [
        {
            "locations": route.get("locations") or [],
            "repository_locations": repo_locs,
            "licenses": route.get("licenses") or [],
            "embargo_months": route.get("embargo_months"),
            "conditions": route.get("conditions") or [],
            "additional_oa_fee": route.get("additional_oa_fee"),
        }
    ]


def _entry_mentions_rrs(entry: dict[str, Any]) -> bool:
    return any(_RRS_RE.search(str(cond)) for cond in (entry.get("conditions") or []))


def _evaluate_self_archiving(
    journal: ComplianceJournalInput,
    ap: dict[str, Any],
    funder_max_embargo: int | None,
    funder_licenses: set[str],
) -> tuple[ComplianceRouteOut, bool, str | None]:
    """Route 3: OPF self-archiving (free, repository-only, preprints separated).

    Returns (route_out, rrs_detected, rrs_note).
    """
    if journal.jisc_oa_prohibited is True:
        return (
            ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason="Publisher prohibits open access deposit",
                source="jisc_opf",
            ),
            False,
            None,
        )
    if journal.jisc_in_opf is not True or not isinstance(journal.jisc_policy, dict):
        return (
            ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="cannot tell",
                reason="No Open Policy Finder record found for this journal",
                missing_fact="Publisher self-archiving policy in Open Policy Finder",
                source="jisc_opf",
            ),
            False,
            None,
        )

    immediate_required = _funder_requires_immediate(ap)
    accepted_entries = _extract_version_entries(journal.jisc_policy, "accepted")
    published_entries = _extract_version_entries(journal.jisc_policy, "published")
    submitted_entries = _extract_version_entries(journal.jisc_policy, "submitted")

    def _accepted(route_lics: set[str]) -> set[str]:
        # A funder that lists accepted licenses decides acceptance on its own
        # list (NWO, for example, accepts cc_by and cc_by_nd); OPEN_LICENSES
        # is the fallback only for funders without a license list.
        return route_lics & funder_licenses if funder_licenses else route_lics & OPEN_LICENSES

    def _license_fail(route_lics: set[str], version_label: str) -> str:
        got = ", ".join(sorted(route_lics))
        if funder_licenses:
            req = ", ".join(sorted(funder_licenses))
            return f"{version_label} repository license ({got}) is not funder-accepted ({req})"
        return (
            f"{version_label} repository license ({got}) is not an open reuse license (e.g. CC-BY)"
        )

    rrs_detected = any(_entry_mentions_rrs(e) for e in (*accepted_entries, *published_entries))
    rrs_note: str | None = None

    # 1. VoR (published) immediate, openly licensed repository sharing = FULL compliant.
    best_vor_cannot_tell: ComplianceRouteOut | None = None
    best_vor_non_compliant: ComplianceRouteOut | None = None
    for entry in published_entries:
        embargo = entry.get("embargo_months")
        lics = _normalize_license_set(entry.get("licenses"))
        accepted_lics = _accepted(lics)
        embargo_ok = (
            embargo == 0
            if immediate_required
            else (
                embargo is not None
                and (funder_max_embargo is None or embargo <= funder_max_embargo)
            )
        )
        if embargo_ok and accepted_lics and not _entry_mentions_rrs(entry):
            lic_label = ", ".join(sorted(accepted_lics))
            license_kind = "funder-accepted license" if funder_licenses else "open license"
            return (
                ComplianceRouteOut(
                    route="self_archiving",
                    label="Self-archiving (Green OA)",
                    status="compliant",
                    reason=(
                        f"Immediate ({embargo}-month embargo) repository sharing of the"
                        f" published version (VoR) under a {license_kind} ({lic_label})"
                    ),
                    source="jisc_opf",
                    details={
                        "version": "published",
                        "embargo_months": embargo,
                        "licenses": sorted(lics),
                    },
                ),
                rrs_detected,
                rrs_note,
            )
        if embargo is not None and funder_max_embargo is not None and embargo > funder_max_embargo:
            best_vor_non_compliant = best_vor_non_compliant or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason=(
                    f"VoR repository embargo is {embargo} months;"
                    f" funder permits at most {funder_max_embargo} months"
                ),
                source="jisc_opf",
                details={
                    "version": "published",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                },
            )
        elif lics and not accepted_lics:
            best_vor_non_compliant = best_vor_non_compliant or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason=_license_fail(lics, "VoR"),
                source="jisc_opf",
                details={
                    "version": "published",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                },
            )
        elif embargo is None or not lics or _entry_mentions_rrs(entry):
            missing = (
                "Published-version (VoR) embargo period"
                if embargo is None
                else "Published-version (VoR) license"
                if not lics
                else "Rights-retention author action"
            )
            best_vor_cannot_tell = best_vor_cannot_tell or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="cannot tell",
                reason=(
                    f"VoR repository sharing is listed, but {missing.lower()} needs confirmation"
                ),
                missing_fact=missing,
                source="jisc_opf",
                details={
                    "version": "published",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                },
            )

    if best_vor_cannot_tell is not None:
        return best_vor_cannot_tell, rrs_detected, rrs_note

    # 2. AAM (accepted): per jb-15b, immediate CC-BY AAM via RRS is conditional / cannot tell
    #    naming the author action; never promoted as equal to Gold/Diamond or VoR.
    best_aam_cannot_tell: ComplianceRouteOut | None = None
    best_aam_non_compliant: ComplianceRouteOut | None = None
    for entry in accepted_entries:
        embargo = entry.get("embargo_months")
        lics = _normalize_license_set(entry.get("licenses"))
        if _entry_mentions_rrs(entry) or (embargo == 0 and _accepted(lics)):
            lic_label = ", ".join(sorted(_accepted(lics) or lics)) or "CC-BY"
            note = (
                f"AAM immediate repository sharing ({lic_label}) depends on author action"
                " (deposit the accepted manuscript with the required license/statement)"
            )
            rrs_note = note
            best_aam_cannot_tell = best_aam_cannot_tell or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="cannot tell",
                reason=note,
                missing_fact="Author deposit and license/rights-retention confirmation",
                author_action=(
                    "Deposit AAM immediately in repository with the required open license"
                ),
                source="jisc_opf",
                details={
                    "version": "accepted",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                    "rights_retention": _entry_mentions_rrs(entry),
                },
            )
            continue
        if embargo is not None and funder_max_embargo is not None and embargo > funder_max_embargo:
            best_aam_non_compliant = best_aam_non_compliant or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason=(
                    f"Accepted manuscript (AAM) embargo is {embargo} months;"
                    f" funder permits at most {funder_max_embargo} months"
                ),
                source="jisc_opf",
                details={
                    "version": "accepted",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                },
            )
            continue
        if lics and not _accepted(lics) and (funder_licenses or immediate_required):
            best_aam_non_compliant = best_aam_non_compliant or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason=_license_fail(lics, "Accepted manuscript (AAM)"),
                source="jisc_opf",
                details={
                    "version": "accepted",
                    "embargo_months": embargo,
                    "licenses": sorted(lics),
                },
            )
            continue
        if embargo is None:
            best_aam_cannot_tell = best_aam_cannot_tell or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="cannot tell",
                reason="AAM repository route listed, but the embargo period is unstated",
                missing_fact="Publisher embargo period for accepted manuscript (AAM)",
                source="jisc_opf",
                details={"version": "accepted", "embargo_months": None, "licenses": sorted(lics)},
            )
        elif not lics:
            best_aam_cannot_tell = best_aam_cannot_tell or ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="cannot tell",
                reason=(
                    f"AAM repository route has {embargo}-month embargo, but the license is unstated"
                ),
                missing_fact="Permitted license for accepted manuscript (AAM)",
                source="jisc_opf",
                details={"version": "accepted", "embargo_months": embargo, "licenses": []},
            )

    if best_aam_cannot_tell is not None:
        return best_aam_cannot_tell, rrs_detected, rrs_note
    if best_vor_non_compliant is not None:
        return best_vor_non_compliant, rrs_detected, rrs_note
    if best_aam_non_compliant is not None:
        return best_aam_non_compliant, rrs_detected, rrs_note

    # 3. Preprint (submitted) only — never counts as peer-reviewed OA compliance.
    if submitted_entries:
        return (
            ComplianceRouteOut(
                route="self_archiving",
                label="Self-archiving (Green OA)",
                status="non-compliant",
                reason=(
                    "Only preprint (submitted version) repository sharing is permitted;"
                    " peer-reviewed AAM/VoR self-archiving is not confirmed"
                ),
                source="jisc_opf",
                details={"version": "submitted"},
            ),
            False,
            None,
        )

    return (
        ComplianceRouteOut(
            route="self_archiving",
            label="Self-archiving (Green OA)",
            status="non-compliant",
            reason="No free repository self-archiving route is permitted for AAM or VoR",
            source="jisc_opf",
        ),
        False,
        None,
    )


def _evaluate_tj() -> ComplianceRouteOut:
    """Route 4: Transformative Journals (retired by cOAlition S)."""
    return ComplianceRouteOut(
        route="tj",
        label="Transformative journal",
        status="non-compliant",
        reason="Transformative Journals route was retired by cOAlition S",
        source="jct",
        retired=True,
    )


def evaluate_compliance(
    funder_id: int,
    funder_name: str | None,
    publications_policy: dict[str, Any] | None,
    journal: ComplianceJournalInput,
    *,
    computed_at: datetime | None = None,
) -> JournalComplianceResponse:
    """Compute the 4-route JCT-mirror compliance answer for one (journal, funder)."""
    stamp = computed_at or datetime.now(UTC)
    structured = policy_structured(publications_policy)
    ap = _archiving_policy(publications_policy)
    funder_max_embargo = _permitted_embargo_months(ap)
    funder_licenses = _required_licenses(ap)

    fully_oa = _evaluate_fully_oa(journal, funder_licenses)
    ta = _evaluate_ta(journal)
    self_archiving, _rrs_detected, rrs_note = _evaluate_self_archiving(
        journal, ap, funder_max_embargo, funder_licenses
    )
    tj = _evaluate_tj()
    routes = [fully_oa, ta, self_archiving, tj]

    fallbacks = [
        ComplianceFallbackOut(
            key="taverne",
            label="Taverne (Art. 25fa)",
            compliant=False,
            conditional=False,
            embargo_months=6,
            license="view-only",
            note=(
                "Informational fallback only: Dutch Art. 25fa allows repository sharing"
                " after a 6-month embargo with a view-only license, which is not compliant"
                " with immediate-OA or open-license funder policies"
            ),
        ),
        ComplianceFallbackOut(
            key="rights_retention",
            label="Rights Retention Strategy (RRS)",
            compliant=False,
            conditional=True,
            embargo_months=0,
            license="cc_by",
            note=rrs_note
            or (
                "Conditional option (not preferred over Gold/Diamond): requires applying"
                " a CC-BY rights-retention statement on submission and depositing the AAM"
                " immediately on publication"
            ),
            author_action=(
                "Include the rights-retention statement in your submission and deposit"
                " the accepted manuscript (AAM) under CC-BY on publication"
            ),
        ),
    ]

    if not structured:
        return JournalComplianceResponse(
            issn_l=journal.issn_l,
            funder_id=funder_id,
            funder_name=funder_name,
            overall_status="cannot tell",
            primary_route=None,
            reason="Funder policy is text-only; verify requirements manually",
            routes=routes,
            fallbacks=fallbacks,
            source="local_engine",
            computed_at=stamp,
        )

    primary_route: ComplianceRouteKey | None = None
    overall_status: ComplianceStatus
    reason: str

    compliant_routes = [r for r in routes if r.status == "compliant"]
    cannot_tell_routes = [r for r in routes if r.status == "cannot tell"]
    if compliant_routes:
        winner = compliant_routes[0]
        primary_route = winner.route
        overall_status = "compliant"
        reason = winner.reason
    elif cannot_tell_routes:
        first = cannot_tell_routes[0]
        primary_route = first.route
        overall_status = "cannot tell"
        reason = first.reason
    else:
        overall_status = "non-compliant"
        reason = (
            "No compliant route found (not fully OA, no eligible transformative agreement,"
            " and no immediate openly licensed VoR repository route)"
        )

    return JournalComplianceResponse(
        issn_l=journal.issn_l,
        funder_id=funder_id,
        funder_name=funder_name,
        overall_status=overall_status,
        primary_route=primary_route,
        reason=reason,
        routes=routes,
        fallbacks=fallbacks,
        source="local_engine",
        computed_at=stamp,
    )


async def load_journal_deals(
    session: AsyncSession, institution_id: int, issn_ls: list[str]
) -> dict[str, list[DealFact]]:
    """Load active covering deals for `issn_ls` under `institution_id`."""
    if not issn_ls:
        return {}
    rows = (
        await session.execute(
            select(
                DealJournal.issn_l,
                Deal.id,
                Deal.esac_id,
                Deal.status,
                Deal.corresponding_authors_only,
                Deal.cap_text,
                Deal.cap_numbers,
                Deal.summary,
                Deal.conditions_text,
            )
            .join(Deal, Deal.id == DealJournal.deal_id)
            .join(DealInstitution, DealInstitution.deal_id == Deal.id)
            .where(
                DealInstitution.institution_id == institution_id,
                DealJournal.issn_l.in_(issn_ls),
                DealJournal.excluded.is_(False),
                Deal.status == "current",
            )
            .distinct()
        )
    ).all()
    by_issn: dict[str, list[DealFact]] = {}
    for row in rows:
        if row.issn_l is None:
            continue
        by_issn.setdefault(row.issn_l, []).append(
            DealFact(
                id=row.id,
                esac_id=row.esac_id,
                status=row.status,
                corresponding_authors_only=row.corresponding_authors_only,
                cap_text=row.cap_text,
                cap_numbers=row.cap_numbers,
                summary=row.summary,
                conditions_text=row.conditions_text,
            )
        )
    return by_issn


async def load_compliance_inputs(
    session: AsyncSession, institution_id: int, *, only_inst_works: bool = False
) -> list[ComplianceJournalInput]:
    """Journal facts of one institution as the engine consumes them: one
    ComplianceJournalInput per journal, active deals attached.

    Shared by refresh_compliance_answers (the funder_compliance_answers
    table) and the JCT calculate prefill's cross-check, so both answer
    from the same facts. With only_inst_works, journals the institution
    never published in drop out: the universe both jobs precompute for.
    """
    from . import search as search_service

    j_stmt = select(
        Journal.issn_l,
        Journal.is_in_doaj,
        Journal.is_oa,
        Journal.apc_prices,
        Journal.latest_apc_euro,
        Journal.oa_status_observed,
        Journal.doaj_in_doaj,
        Journal.doaj_has_apc,
        Journal.doaj_licenses,
        Journal.fused_oa_model,
        Journal.fused_has_apc,
        Journal.jisc_in_opf,
        Journal.jisc_oa_prohibited,
        Journal.jisc_policy,
        JournalFlags.openaire_diamond,
        JournalFlags.deal_covered,
        JournalFlags.deal_cap_reached,
        JournalFlags.works_count,
    ).join(
        JournalFlags,
        (JournalFlags.issn_l == Journal.issn_l) & (JournalFlags.institution_id == institution_id),
    )
    if only_inst_works:
        j_stmt = j_stmt.where(JournalFlags.works_count > 0)
    journals = (await session.execute(j_stmt)).all()
    deal_issns = [r.issn_l for r in journals if r.deal_covered]
    deals_by_issn: dict[str, list[DealFact]] = {}
    for at in range(0, len(deal_issns), 5_000):
        deals_by_issn.update(
            await load_journal_deals(session, institution_id, deal_issns[at : at + 5_000])
        )

    inputs: list[ComplianceJournalInput] = []
    for row in journals:
        deal_facts = tuple(
            DealFact(
                id=d.id,
                esac_id=d.esac_id,
                publisher_name=d.publisher_name,
                status=d.status,
                corresponding_authors_only=d.corresponding_authors_only,
                cap_text=d.cap_text,
                cap_numbers=d.cap_numbers,
                summary=d.summary,
                conditions_text=d.conditions_text,
                cap_reached=bool(row.deal_cap_reached),
            )
            for d in deals_by_issn.get(row.issn_l, ())
        )
        oa_type_val = search_service.oa_type_value(
            row.is_in_doaj,
            row.is_oa,
            row.latest_apc_euro is not None,
            search_service.has_positive_openalex_price(row.apc_prices),
            bool(deal_facts) or bool(row.deal_covered),
            row.oa_status_observed,
            doaj_in_doaj=row.doaj_in_doaj,
            doaj_has_apc=row.doaj_has_apc,
            openaire_diamond=bool(row.openaire_diamond),
            fused_oa_model=row.fused_oa_model,
            fused_has_apc=row.fused_has_apc,
        )
        inputs.append(
            ComplianceJournalInput(
                issn_l=row.issn_l,
                oa_type=oa_type_val,
                doaj_in_doaj=row.doaj_in_doaj,
                doaj_licenses=row.doaj_licenses if isinstance(row.doaj_licenses, list) else None,
                jisc_in_opf=row.jisc_in_opf,
                jisc_oa_prohibited=row.jisc_oa_prohibited,
                jisc_policy=row.jisc_policy if isinstance(row.jisc_policy, dict) else None,
                deals=deal_facts,
            )
        )
    return inputs


async def refresh_compliance_answers(
    session: AsyncSession,
    *,
    institution_ids: list[int] | None = None,
    funder_ids: list[int] | None = None,
    only_inst_works: bool = False,
) -> dict[str, int]:
    """Compute and upsert funder_compliance_answers rows for active institutions x funders."""
    inst_stmt = select(Institution.id)
    if institution_ids:
        inst_stmt = inst_stmt.where(Institution.id.in_(institution_ids))
    inst_ids = list((await session.execute(inst_stmt)).scalars())

    target_funders = funder_ids if funder_ids is not None else list(PRIORITY_FUNDER_IDS)
    funders = list(
        (
            await session.execute(select(JiscFunder).where(JiscFunder.id.in_(target_funders)))
        ).scalars()
    )
    if not inst_ids or not funders:
        return {"institutions": len(inst_ids), "funders": len(funders), "rows": 0}

    now = datetime.now(UTC)
    total_rows = 0
    for inst_id in inst_ids:
        inputs = await load_compliance_inputs(session, inst_id, only_inst_works=only_inst_works)

        batch: list[dict[str, Any]] = []
        for funder in funders:
            for inp in inputs:
                res = evaluate_compliance(
                    funder.id, funder.name, funder.publications_policy, inp, computed_at=now
                )
                batch.append(
                    {
                        "institution_id": inst_id,
                        "issn_l": inp.issn_l,
                        "funder_id": funder.id,
                        "overall_status": res.overall_status,
                        "primary_route": res.primary_route,
                        "reason": res.reason,
                        "routes": [r.model_dump(mode="json") for r in res.routes],
                        "fallbacks": {"items": [f.model_dump(mode="json") for f in res.fallbacks]},
                        "computed_at": now,
                    }
                )
                if len(batch) >= _UPSERT_CHUNK:
                    await _upsert_answers(session, batch)
                    total_rows += len(batch)
                    batch.clear()
        if batch:
            await _upsert_answers(session, batch)
            total_rows += len(batch)
    await session.commit()
    return {"institutions": len(inst_ids), "funders": len(funders), "rows": total_rows}


async def _upsert_answers(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    stmt = pg_insert(FunderComplianceAnswer).values(rows)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["institution_id", "issn_l", "funder_id"],
            set_={
                "overall_status": stmt.excluded.overall_status,
                "primary_route": stmt.excluded.primary_route,
                "reason": stmt.excluded.reason,
                "routes": stmt.excluded.routes,
                "fallbacks": stmt.excluded.fallbacks,
                "computed_at": stmt.excluded.computed_at,
            },
        )
    )
