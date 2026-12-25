"""Tests for JB-15 Part 1: jisc_normalize fixes, funder_fit fixes, and 4-route compliance engine."""

from journal_browser.harvest.jisc_normalize import (
    _free_repo_embargo,
    _has_free_repo_route,
    _merge_policies,
)
from journal_browser.services.compliance import (
    ComplianceJournalInput,
    DealFact,
    _join_or,
    _licence_label,
    _licence_labels,
    evaluate_compliance,
    is_capped_deal,
    is_discount_only_deal,
)
from journal_browser.services.funder_fit import (
    JournalFacts,
    compute_funder_fit,
    policy_structured,
)

IMMEDIATE_CC_BY_POLICY = {
    "archiving_policy": {
        "requirement": "requires",
        "when": {"when": "on_publication"},
        "license": [{"license": "cc_by", "applies": "to_all"}],
    }
}

EMBARGO_6M_POLICY = {
    "archiving_policy": {
        "requirement": "requires",
        "when": {
            "when": "at_earliest_opportunity",
            "permitted_embargo": {"amount": 6, "units": "months"},
        },
        "license": [{"license": "cc_by"}, {"license": "cc_by_nd"}],
    }
}


def test_merge_policies_separates_paid_and_free_routes():
    payload = {
        "publisher_policy": [
            {
                "id": 1,
                "open_access_prohibited": "no",
                "permitted_oa": [
                    {
                        "article_version": ["accepted"],
                        "additional_oa_fee": "yes",
                        "license": [{"license": "cc_by"}],
                        "location": {
                            "location": ["institutional_repository"],
                            "embargo": [{"amount_units": 0, "units": "months"}],
                        },
                    },
                    {
                        "article_version": ["accepted"],
                        "additional_oa_fee": "no",
                        "license": [{"license": "cc_by_nc_nd"}],
                        "location": {
                            "location": ["institutional_repository"],
                            "embargo": [{"amount_units": 12, "units": "months"}],
                        },
                    },
                ],
            }
        ]
    }
    policy = _merge_policies([payload], 42)
    accepted = policy["routes"]["accepted"]
    # Summary reflects the free route only — never polluted by paid 0m / CC-BY.
    assert accepted["fee_only"] is False
    assert accepted["embargo_months"] == 12
    assert accepted["licenses"] == ["cc_by_nc_nd"]
    assert accepted["paid_route"]["embargo_months"] == 0
    assert accepted["paid_route"]["licenses"] == ["cc_by"]
    assert accepted["free_route"]["embargo_months"] == 12
    assert accepted["free_route"]["licenses"] == ["cc_by_nc_nd"]
    assert len(accepted["entries"]) == 2
    assert _free_repo_embargo(policy, "accepted") == 12
    assert _has_free_repo_route(policy, "accepted") is True


def test_has_free_repo_route_excludes_non_repository_locations():
    payload = {
        "publisher_policy": [
            {
                "id": 2,
                "open_access_prohibited": "no",
                "permitted_oa": [
                    {
                        "article_version": ["accepted"],
                        "additional_oa_fee": "no",
                        "location": {"location": ["authors_homepage", "academic_social_network"]},
                    },
                    {
                        "article_version": ["published"],
                        "additional_oa_fee": "no",
                        "location": {"location": ["this_journal"]},
                    },
                ],
            }
        ]
    }
    policy = _merge_policies([payload], 7)
    assert _has_free_repo_route(policy, "accepted") is False
    assert _has_free_repo_route(policy, "published") is False


def test_funder_fit_handles_scalar_archiving_policy():
    scalar_policy = {"archiving_policy": "can"}
    assert policy_structured(scalar_policy) is False
    fit = compute_funder_fit(
        scalar_policy,
        JournalFacts(
            oa_type="subscription",
            prohibited=False,
            sa_submitted=False,
            sa_accepted=True,
            sa_published=False,
            deal_covered=False,
        ),
    )
    assert fit.status is None
    assert "text only" in fit.reasons[0]


def test_funder_fit_uses_known_embargo_and_checks_license():
    fit = compute_funder_fit(
        EMBARGO_6M_POLICY,
        JournalFacts(
            oa_type="subscription",
            prohibited=False,
            sa_submitted=False,
            sa_accepted=True,
            sa_published=False,
            deal_covered=False,
            embargo_accepted_months=12,
            accepted_licenses=["cc_by_nc_nd"],
        ),
    )
    assert fit.status == "no"
    assert any("embargo for the accepted manuscript is 12 months" in r for r in fit.reasons)
    assert any(
        "The publisher allows CC BY-NC-ND for the accepted manuscript, but the funder only"
        " accepts CC BY or CC BY-ND." in r
        for r in fit.reasons
    )
    assert not any("has not stated" in r for r in fit.reasons)


def test_funder_fit_separates_preprints_from_peer_reviewed():
    fit = compute_funder_fit(
        IMMEDIATE_CC_BY_POLICY,
        JournalFacts(
            oa_type="subscription",
            prohibited=False,
            sa_submitted=True,
            sa_accepted=False,
            sa_published=False,
            deal_covered=False,
        ),
    )
    assert fit.status == "check"
    assert any("Only the preprint" in r for r in fit.reasons)


def test_licence_display_labels():
    assert _licence_label("cc_by") == "CC BY"
    assert _licence_label("cc_by_nc_nd") == "CC BY-NC-ND"
    assert _licence_label("cc0") == "CC0"
    assert _licence_labels({"cc_by_nc", "cc_by"}) == "CC BY, CC BY-NC"
    assert _join_or(["CC BY", "CC BY-ND"]) == "CC BY or CC BY-ND"
    # Unknown slugs pass through unchanged.
    assert _licence_label("other_licence") == "other_licence"


def test_deal_classification_helpers():
    discount_only = DealFact(id=1, summary="A 90% discount on publishing in hybrid journals.")
    mixed = DealFact(
        id=2,
        summary=(
            "Publish without any costs open access in 900+ hybrid journals"
            " and with a 20% discount in full OA."
        ),
    )
    uncapped = DealFact(id=3, summary="Publish free of charge.", corresponding_authors_only=False)
    capped = DealFact(id=4, summary="Publish free of charge.", cap_text="100 articles per year")
    assert is_discount_only_deal(discount_only) is True
    assert is_discount_only_deal(mixed) is False
    assert is_discount_only_deal(mixed, fully_oa=True) is True
    assert is_discount_only_deal(uncapped, fully_oa=True) is False
    assert is_discount_only_deal(uncapped) is False
    assert is_capped_deal(uncapped) is False
    assert is_capped_deal(capped) is True


def test_compliance_fully_oa_and_retired_tj():
    res = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(issn_l="1234-5678", oa_type="diamond", doaj_in_doaj=True),
    )
    assert res.overall_status == "compliant"
    assert res.primary_route == "fully_oa"
    by_route = {r.route: r for r in res.routes}
    assert by_route["tj"].retired is True
    assert by_route["tj"].status == "non-compliant"
    fb = {f.key: f for f in res.fallbacks}
    assert fb["taverne"].compliant is False
    assert fb["rights_retention"].conditional is True
    assert fb["rights_retention"].author_action


def test_compliance_ta_deal_rules():
    # Active, uncapped, not CA-only -> compliant
    ok = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            deals=(DealFact(id=1, esac_id="abc2026ukb", corresponding_authors_only=False),),
        ),
    )
    assert ok.overall_status == "compliant"
    assert ok.primary_route == "ta"

    # CA-only -> cannot tell naming condition
    ca = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            deals=(DealFact(id=2, esac_id="ca2026ukb", corresponding_authors_only=True),),
        ),
    )
    ta_ca = next(r for r in ca.routes if r.route == "ta")
    assert ta_ca.status == "cannot tell"
    assert "corresponding author" in ta_ca.reason.lower()

    # Capped -> cannot tell naming cap
    cap = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            deals=(DealFact(id=3, esac_id="cap2026ukb", cap_text="200 articles"),),
        ),
    )
    ta_cap = next(r for r in cap.routes if r.route == "ta")
    assert ta_cap.status == "cannot tell"
    assert "cap" in ta_cap.reason.lower()

    # Discount-only -> non-compliant (excluded)
    disc = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            jisc_in_opf=True,
            jisc_oa_prohibited=True,
            deals=(DealFact(id=4, summary="20% discount on APCs."),),
        ),
    )
    assert disc.overall_status == "non-compliant"
    ta_disc = next(r for r in disc.routes if r.route == "ta")
    assert ta_disc.status == "non-compliant"
    assert "discount" in ta_disc.reason.lower()


def test_compliance_self_archiving_vor_vs_aam_rrs_vs_preprint():
    # Immediate CC-BY VoR in repository -> full compliant
    vor_policy = _merge_policies(
        [
            {
                "publisher_policy": [
                    {
                        "id": 10,
                        "open_access_prohibited": "no",
                        "permitted_oa": [
                            {
                                "article_version": ["published"],
                                "additional_oa_fee": "no",
                                "license": [{"license": "cc_by"}],
                                "location": {
                                    "location": ["institutional_repository"],
                                    "embargo": [{"amount_units": 0, "units": "months"}],
                                },
                            }
                        ],
                    }
                ]
            }
        ],
        10,
    )
    vor = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1111-2222", oa_type="subscription", jisc_in_opf=True, jisc_policy=vor_policy
        ),
    )
    assert vor.overall_status == "compliant"
    assert vor.primary_route == "self_archiving"

    # Immediate CC-BY AAM (RRS-style) -> conditional / cannot tell naming author action
    aam_policy = _merge_policies(
        [
            {
                "publisher_policy": [
                    {
                        "id": 11,
                        "open_access_prohibited": "no",
                        "permitted_oa": [
                            {
                                "article_version": ["accepted"],
                                "additional_oa_fee": "no",
                                "license": [{"license": "cc_by"}],
                                "location": {
                                    "location": ["institutional_repository"],
                                    "embargo": [{"amount_units": 0, "units": "months"}],
                                },
                            }
                        ],
                    }
                ]
            }
        ],
        11,
    )
    aam = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1111-2222", oa_type="subscription", jisc_in_opf=True, jisc_policy=aam_policy
        ),
    )
    assert aam.overall_status == "cannot tell"
    sa_aam = next(r for r in aam.routes if r.route == "self_archiving")
    assert sa_aam.author_action

    # Preprint only -> non-compliant
    preprint_policy = _merge_policies(
        [
            {
                "publisher_policy": [
                    {
                        "id": 12,
                        "open_access_prohibited": "no",
                        "permitted_oa": [
                            {
                                "article_version": ["submitted"],
                                "additional_oa_fee": "no",
                                "license": [{"license": "cc_by"}],
                                "location": {
                                    "location": ["preprint_repository"],
                                    "embargo": [{"amount_units": 0, "units": "months"}],
                                },
                            }
                        ],
                    }
                ]
            }
        ],
        12,
    )
    pre = evaluate_compliance(
        459,
        "NWO",
        IMMEDIATE_CC_BY_POLICY,
        ComplianceJournalInput(
            issn_l="1111-2222",
            oa_type="subscription",
            jisc_in_opf=True,
            jisc_policy=preprint_policy,
        ),
    )
    assert pre.overall_status == "non-compliant"
    sa_pre = next(r for r in pre.routes if r.route == "self_archiving")
    assert "preprint" in sa_pre.reason.lower()


def _vor_policy(license_slug: str) -> dict:
    """One free repository VoR entry, 0-month embargo, given license."""
    return _merge_policies(
        [
            {
                "publisher_policy": [
                    {
                        "id": 20,
                        "open_access_prohibited": "no",
                        "permitted_oa": [
                            {
                                "article_version": ["published"],
                                "additional_oa_fee": "no",
                                "license": [{"license": license_slug}],
                                "location": {
                                    "location": ["institutional_repository"],
                                    "embargo": [{"amount_units": 0, "units": "months"}],
                                },
                            }
                        ],
                    }
                ]
            }
        ],
        20,
    )


def test_vor_funder_accepted_license_is_compliant_even_without_cc_by():
    """NWO accepts cc_by AND cc_by_nd: a 0-month VoR route under cc_by_nd is
    compliant; the route license only needs to be funder-accepted."""
    res = evaluate_compliance(
        459,
        "NWO",
        EMBARGO_6M_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            jisc_in_opf=True,
            jisc_policy=_vor_policy("cc_by_nd"),
        ),
    )
    sa = next(r for r in res.routes if r.route == "self_archiving")
    assert sa.status == "compliant"
    assert "CC BY-ND" in sa.reason


def test_vor_license_outside_funder_list_is_non_compliant():
    res = evaluate_compliance(
        459,
        "NWO",
        EMBARGO_6M_POLICY,
        ComplianceJournalInput(
            issn_l="1234-5678",
            oa_type="hybrid",
            jisc_in_opf=True,
            jisc_policy=_vor_policy("cc_by_nc"),
        ),
    )
    sa = next(r for r in res.routes if r.route == "self_archiving")
    assert sa.status == "non-compliant"
    assert "only accepts" in sa.reason
