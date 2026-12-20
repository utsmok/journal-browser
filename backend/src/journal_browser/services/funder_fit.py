"""Funder-OA-policy fit for a journal: pure tier engine + SQL twin.

The tier engine (compute_funder_fit) is the source of truth for status and
reasons. fit_case() mirrors the same rule order as a SQL CASE for facet
counts, where evaluating the whole corpus in Python would defeat the shared
base pass. Change them together or not at all."""

from dataclasses import dataclass, field
from typing import Any, Literal, cast

from sqlalchemy import ColumnExpressionArgument, case, or_
from sqlalchemy.sql.elements import ColumnElement

#: Rule 4: funder deposit timing values that require immediate deposit.
IMMEDIATE = "at_earliest_opportunity"
IMMEDIATE_WHEN = frozenset({"at_earliest_opportunity", "on_publication", "on_acceptance"})

#: Funder policy tiers; None = funder policy is text-only, no tier exists.
FitStatus = Literal["compliant", "check", "no"]


@dataclass
class JournalFacts:
    """The per-journal columns the rules read; one row of the search base."""

    oa_type: str
    prohibited: bool | None
    sa_submitted: bool | None
    sa_accepted: bool | None
    sa_published: bool | None
    deal_covered: bool
    publisher_name: str | None = None
    embargo_accepted_months: int | None = None
    embargo_published_months: int | None = None
    accepted_licenses: list[str] | None = None
    published_licenses: list[str] | None = None
    deal_ca_only: bool | None = None
    deal_capped: bool = False
    deal_cap_reached: bool = False
    deal_discount_only: bool = False


@dataclass
class FunderFit:
    status: FitStatus | None
    reasons: list[str] = field(default_factory=list)


def _archiving_policy(publications_policy: dict[str, Any] | None) -> dict[str, Any]:
    """Return archiving_policy as a dict; scalar values (e.g. 'can') become {}."""
    if not isinstance(publications_policy, dict):
        return {}
    ap = publications_policy.get("archiving_policy")
    return ap if isinstance(ap, dict) else {}


def _permitted_embargo_months(archiving_policy: dict[str, Any]) -> int | None:
    """Funder's max permitted embargo in months; 0 for immediate deposit without embargo."""
    when = archiving_policy.get("when")
    if not isinstance(when, dict):
        return None
    raw_embargo = when.get("permitted_embargo")
    if isinstance(raw_embargo, dict):
        amount = raw_embargo.get("amount")
        units = str(raw_embargo.get("units") or "").lower()
        try:
            months = int(amount) if amount is not None else None
        except (TypeError, ValueError):
            months = None
        if months is not None:
            if units.startswith("year"):
                return months * 12
            if units.startswith("month"):
                return months
    if when.get("when") in IMMEDIATE_WHEN:
        return 0
    return None


def _required_licenses(archiving_policy: dict[str, Any]) -> set[str]:
    """Normalized funder-accepted license slugs from archiving_policy.license."""
    raw = archiving_policy.get("license")
    if not isinstance(raw, list):
        return set()
    out: set[str] = set()
    for item in raw:
        if isinstance(item, dict) and item.get("license"):
            out.add(str(item["license"]).strip().lower())
        elif isinstance(item, str) and item.strip():
            out.add(item.strip().lower())
    return out


def _license_mismatch(route_licenses: list[str] | None, required: set[str]) -> str | None:
    """Describe a mismatch when both route and funder specify licenses with no overlap."""
    if not route_licenses or not required:
        return None
    normalized = {lic.strip().lower() for lic in route_licenses if lic}
    if not normalized or (normalized & required):
        return None
    req_label = ", ".join(sorted(required))
    got_label = ", ".join(sorted(normalized))
    return f"License mismatch: route allows {got_label}, funder requires {req_label}"


def policy_structured(publications_policy: dict[str, Any] | None) -> bool:
    """True when the OPF payload carries a structured archiving_policy
    dict (201/202 funders); text-only or scalar policies get no tier."""
    return isinstance(publications_policy, dict) and isinstance(
        publications_policy.get("archiving_policy"), dict
    )


def compute_funder_fit(
    publications_policy: dict[str, Any] | None, facts: JournalFacts
) -> FunderFit:
    """Rule tiers, first match wins (spec order):

    1. publisher prohibits OA deposit -> no
    2. gold/diamond journal -> compliant
    3. transformative deal (active, non-discount; capped/CA-only -> check)
    4. peer-reviewed repository green route (accepted/published; separate from preprint)
    5. preprint-only (submitted) -> check (clearly flagged as preprint only)
    6. otherwise -> no
    """
    if not policy_structured(publications_policy):
        return FunderFit(None, ["Funder policy is text-only; check manually"])
    ap = _archiving_policy(publications_policy)
    if facts.prohibited:
        return FunderFit("no", ["Publisher prohibits OA deposit"])
    if facts.oa_type in ("gold", "diamond"):
        return FunderFit("compliant", ["Fully OA journal (DOAJ-registered)"])
    if facts.deal_covered and not facts.deal_discount_only:
        name = facts.publisher_name or "publisher"
        if facts.deal_cap_reached:
            return FunderFit(
                "check",
                [f"Transformative agreement ({name}) has reached its article cap"],
            )
        if facts.deal_capped:
            return FunderFit(
                "check",
                [f"Transformative agreement ({name}) is capped; check remaining quota"],
            )
        if facts.deal_ca_only:
            return FunderFit(
                "check",
                [
                    f"Transformative agreement ({name}) covers corresponding authors only;"
                    " confirm affiliation"
                ],
            )
        return FunderFit("compliant", [f"Covered by a transformative agreement ({name})"])

    raw_when = ap.get("when")
    when: dict[str, Any] = raw_when if isinstance(raw_when, dict) else {}
    when_val = when.get("when")
    funder_max_embargo = _permitted_embargo_months(ap)
    funder_licenses = _required_licenses(ap)

    # Check peer-reviewed self-archiving (accepted / published) separately from preprints.
    if facts.sa_accepted or facts.sa_published:
        reasons: list[str] = []
        status: FitStatus = "check"
        embargo = (
            facts.embargo_published_months
            if facts.sa_published and facts.embargo_published_months is not None
            else facts.embargo_accepted_months
        )
        licenses = (
            facts.published_licenses
            if facts.sa_published and facts.published_licenses
            else facts.accepted_licenses
        )
        version_label = (
            "published version (VoR)" if facts.sa_published else "accepted manuscript (AAM)"
        )
        if embargo is not None:
            if funder_max_embargo is not None and embargo > funder_max_embargo:
                status = "no"
                reasons.append(
                    f"Green route ({version_label}) has a {embargo}-month embargo;"
                    f" funder permits at most {funder_max_embargo} months"
                )
            else:
                reasons.append(f"Green route ({version_label}) embargo is {embargo} months")
        else:
            reasons.append(
                f"Green route ({version_label}) available; publisher embargo is unstated,"
                " verify the funder's deposit timing"
            )
        mismatch = _license_mismatch(licenses, funder_licenses)
        if mismatch:
            status = "no"
            reasons.append(mismatch)
        if when_val in IMMEDIATE_WHEN and embargo is None:
            reasons.append("Funder requires immediate deposit")
        return FunderFit(status, reasons)

    if facts.sa_submitted:
        return FunderFit(
            "check",
            [
                "Preprint (submitted) repository sharing only;"
                " peer-reviewed version (AAM/VoR) self-archiving is not confirmed"
            ],
        )

    if facts.deal_discount_only:
        return FunderFit(
            "no",
            ["Discount-only publisher deal does not count as compliant OA coverage"],
        )
    return FunderFit("no", ["No OA route or agreement found for this journal"])


def fit_case(
    oa_type: ColumnExpressionArgument[str],
    deal_covered: ColumnExpressionArgument[bool],
    prohibited: ColumnExpressionArgument[bool | None],
    sa_submitted: ColumnExpressionArgument[bool | None],
    sa_accepted: ColumnExpressionArgument[bool | None],
    sa_published: ColumnExpressionArgument[bool | None],
) -> ColumnElement[str]:
    """SQL twin of compute_funder_fit's status tiers. Only valid for a
    structured funder (the deal branch requires it); the text-only path
    never reaches SQL. Keep in rule order with compute_funder_fit."""
    # ORM class attributes bind as ColumnExpressionArgument; the operator
    # methods used here are declared on ColumnElement, so rebind once.
    oa_type = cast(ColumnElement[str], oa_type)
    deal_covered = cast(ColumnElement[bool], deal_covered)
    prohibited = cast(ColumnElement[bool | None], prohibited)
    sa_submitted = cast(ColumnElement[bool | None], sa_submitted)
    sa_accepted = cast(ColumnElement[bool | None], sa_accepted)
    sa_published = cast(ColumnElement[bool | None], sa_published)
    return case(
        (prohibited.is_(True), "no"),
        (oa_type.in_(("gold", "diamond")), "compliant"),
        (deal_covered.is_(True), "compliant"),
        (or_(sa_submitted.is_(True), sa_accepted.is_(True), sa_published.is_(True)), "check"),
        else_="no",
    )
