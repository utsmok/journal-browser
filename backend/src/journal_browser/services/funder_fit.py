"""Funder-OA-policy fit for a journal: pure tier engine + SQL twin.

The tier engine (compute_funder_fit) is the source of truth for status and
reasons. fit_case() mirrors the same rule order as a SQL CASE for facet
counts, where evaluating the whole corpus in Python would defeat the shared
base pass. Change them together or not at all."""

from dataclasses import dataclass, field
from typing import Any, Literal, cast

from sqlalchemy import ColumnExpressionArgument, case, or_
from sqlalchemy.sql.elements import ColumnElement

from .licences import _join_or, _licence_label, _licence_labels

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
        return FunderFit(
            None,
            ["The funder's policy is published as text only, so check the requirements manually."],
        )
    ap = _archiving_policy(publications_policy)
    if facts.prohibited:
        return FunderFit(
            "no",
            ["The publisher does not allow this article to be deposited in a repository."],
        )
    if facts.oa_type in ("gold", "diamond"):
        kind = (
            "diamond open access journal"
            if facts.oa_type == "diamond"
            else "gold open access journal"
        )
        return FunderFit(
            "compliant",
            [f"This is a {kind}, so publishing there makes the article open access immediately."],
        )
    if facts.deal_covered and not facts.deal_discount_only:
        name = facts.publisher_name or "the publisher"
        if facts.deal_cap_reached:
            return FunderFit(
                "check",
                [
                    f"The transformative agreement with {name} has used up its article cap"
                    " for this year."
                ],
            )
        if facts.deal_capped:
            return FunderFit(
                "check",
                [
                    f"The transformative agreement with {name} has an article cap, so it may"
                    " not cover your article this year."
                ],
            )
        if facts.deal_ca_only:
            return FunderFit(
                "check",
                [f"The transformative agreement with {name} covers corresponding authors only."],
            )
        return FunderFit(
            "compliant",
            [f"A transformative agreement with {name} covers this journal, with no article cap."],
        )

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
        version_label = "published version" if facts.sa_published else "accepted manuscript"
        if embargo is not None:
            if funder_max_embargo is not None and embargo > funder_max_embargo:
                status = "no"
                reasons.append(
                    f"The embargo for the {version_label} is {embargo} months, but the funder"
                    f" allows at most {funder_max_embargo} months."
                )
            else:
                sharing = "immediately" if embargo == 0 else f"after a {embargo}-month embargo"
                reasons.append(f"The {version_label} can be deposited in a repository {sharing}.")
        else:
            reasons.append(
                f"The {version_label} can be deposited in a repository, but the publisher has"
                " not stated an embargo period, so check the funder's requirements for when"
                " to deposit."
            )
        route_licenses = {lic.strip().lower() for lic in licenses or [] if lic}
        if route_licenses and funder_licenses and not (route_licenses & funder_licenses):
            status = "no"
            got = _licence_labels(route_licenses)
            req = _join_or(_licence_label(s) for s in funder_licenses)
            reasons.append(
                f"The publisher allows {got} for the {version_label}, but the funder only"
                f" accepts {req}."
            )
        if when_val in IMMEDIATE_WHEN and embargo is None:
            reasons.append("The funder requires immediate deposit in a repository.")
        return FunderFit(status, reasons)

    if facts.sa_submitted:
        return FunderFit(
            "check",
            [
                "Only the preprint, the version before peer review, can be shared in a"
                " repository. No policy entry allows sharing the accepted manuscript or the"
                " published version."
            ],
        )

    if facts.deal_discount_only:
        return FunderFit(
            "no",
            [
                "A transformative agreement with this publisher only gives a discount on the"
                " open access fee. It does not count as full open access coverage."
            ],
        )
    return FunderFit("no", ["No open access route or agreement was found for this journal."])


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
