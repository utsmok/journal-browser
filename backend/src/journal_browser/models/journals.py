from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Integer,
    Numeric,
    Sequence,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

#: Stamps journals.ingest_seq on every OpenAlex upsert; registered on the
#: metadata so create_all (tests) builds it like migration 0017 does.
JOURNALS_INGEST_SEQ = Sequence("journals_ingest_seq", metadata=Base.metadata)


class Journal(Base):
    """Normalized OpenAlex source. Raw payload lives in source_records."""

    __tablename__ = "journals"

    issn_l: Mapped[str] = mapped_column(String(9), primary_key=True)
    openalex_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Canonical publisher display name (OpenAlex lineage root, resolved by
    # jobs/harvest_publishers.py); NULL/empty groups by publisher_name.
    publisher_canonical: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher_id: Mapped[int | None] = mapped_column(ForeignKey("publishers.id"), nullable=True)
    type: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_oa: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_in_doaj: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    homepage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    issns: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    alternate_titles: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    topics: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    apc_prices: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    summary_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    counts_by_year: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    works_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cited_by_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Corpus cutoff (owner decision 2026-10-23, superseding decision 12):
    # total works in the 2020+ window, derived at upsert time from
    # counts_by_year. Journals with <= 3 works are presentation-excluded.
    last_active_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    works_2020_plus: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    in_scimago: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # OpenAlex listed_in: curated lists naming the venue (cwts-core, doaj,
    # norway-1, jufo-1, erih-plus, ...). NULL = never harvested with it.
    # Feeds the recommendation eligibility rule (services/search/recommendable.py).
    listed_in: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # Global denormalized search columns (institution-neutral), refreshed by
    # harvest.denorm; the per-institution state lives in journal_flags.
    latest_quartile: Mapped[str | None] = mapped_column(String(4), nullable=True)
    # Two prices, kept apart (harvest.denorm.refresh_apcs writes both; search
    # sorts and filters on the list price first, the paid amount second).
    # latest_apc_* is the observed paid amount: the mean of the newest
    # OpenAPC period with at least one article whose amount is above zero,
    # and that period. Articles an agreement paid for reach OpenAPC as €0
    # or without an amount, so they never set it.
    latest_apc_euro: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    latest_apc_period: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # list_price_* is the publisher's list price: the OpenAlex apc_prices
    # entry (EUR, else USD, else one that converts to EUR, else the first),
    # else the DOAJ maximum APC. amount and currency are the original;
    # euro converts at the Jan 1 ECB rate of the last refresh (NULL when the
    # currency has no rate). Neither source dates its price: year is the
    # year that source was last harvested for the journal.
    list_price_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the journals refresh route last fetched this journal's source
    # payload, stamped even when the payload was unchanged (ingest skips
    # duplicates, so source_records.harvested_at cannot serve). The
    # weekly refresh-stale slice orders on it.
    openalex_payload_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    list_price_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    list_price_amount: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    list_price_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    list_price_euro: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    # Modal non-green Work oa_status across the journal's most recent works
    # (harvest/journal_oa.py), sampled because OpenAlex marks the venue
    # is_oa without saying which OA color. bronze/closed/green mean "no OA
    # color observed"; oa_type falls back to deal/subscription for them.
    oa_status_observed: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Modal OpenAlex work language (ISO 639-1, e.g. "en", "nl") across the
    # journal's openalex_works (harvest/openalex_works.py rebuild); NULL =
    # never observed. Journal-level attribute: works carry the language,
    # OpenAlex sources do not (feedback 2026-11-05).
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # DOAJ journal-record canon (harvest/doaj.py): the authoritative OA-model
    # source. doaj_in_doaj is tri-state until a full DOAJ sweep stamps the
    # OA candidates that did not match; classification treats NULL as
    # "unknown", never as membership.
    doaj_in_doaj: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # DOAJ apc.has_apc: the venue's own charge declaration. True = charges
    # exist (gold evidence); False = diamond.
    doaj_has_apc: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    doaj_apc_max: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    doaj_apc_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    doaj_homepage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    doaj_harvested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # DOAJ journal-record details kept from the same CSV sweep (harvest/
    # doaj.py): the license list (delayed variants included), the digital-
    # preservation services, manuscript languages, subjects and keywords,
    # the year full-OA publishing started, the BOAI compliance flag, and
    # the review process. NULL = never swept; the sweep overwrites on
    # every run, so the columns always mirror the newest CSV.
    # none_as_null: a Python None is stored as SQL NULL, not as a JSON null
    # scalar, which jsonb_array_length and the facet queries reject.
    doaj_licenses: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    doaj_persistence: Mapped[list[Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    doaj_languages: Mapped[list[Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    doaj_subjects: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    doaj_oa_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doaj_boai: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    doaj_review_process: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Principles of Transparency fields from the same DOAJ CSV sweep
    # (harvest/doaj.py): waiver policy (+ URL), editorial board URL,
    # plagiarism screening policy, deposit policy directory (+ URL),
    # aims & scope URL, and the journal's record URL at DOAJ. One dict
    # keyed by field name; keys absent when the CSV cell was empty. NULL
    # = never swept; the sweep overwrites on every run.
    doaj_principles: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # Fused venue facts (harvest/venue_fusion.py): bibliocanon's venue
    # fusion over the stored DOAJ record and the stored OpenAlex source
    # payload. fused_has_apc carries the DOAJ charge declaration through
    # the library's authority rules, so an OpenAlex list price no longer
    # overrides a DOAJ no-fee answer; fused_oa_model is the library's
    # diamond/gold/open model (services/search/classify.py reads both).
    # fused_provenance keeps the per-field source values for the OA-model
    # fields (journal detail endpoint); NULL before the first fusion run.
    fused_has_apc: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    fused_oa_model: Mapped[str | None] = mapped_column(String(8), nullable=True)
    fused_provenance: Mapped[list[Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    fused_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # ISO 4 title abbreviation computed from the ISSN LTWA word table
    # (harvest/ltwa_abbrevs.py + journal_browser.ltwa). Approximate by
    # design; the UI shows it as secondary text only.
    short_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Per-column provenance for the two columns several sources fill:
    # "wikidata" when the SPARQL gap fill (harvest/wikidata_journals.py)
    # wrote the value, NULL for the original OpenAlex sweep value. The
    # gap fill writes only WHERE the column is NULL, so it never
    # overwrites an OpenAlex or DOAJ-derived value.
    homepage_url_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    language_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the Wikidata gap fill last asked about this journal. The fill
    # takes never-asked journals first, so each capped run moves on to new
    # ones instead of asking again about titles Wikidata does not know.
    wikidata_checked_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # Crossref journal record (harvest/crossref_journals.py): DOI counts
    # per issued year ({year: count}) and the metadata-coverage fractions
    # ({coverage key: fraction}). NULL = never fetched or Crossref does
    # not know the journal (it 404s on DOAJ-only titles).
    crossref_dois_by_year: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    crossref_coverage: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    crossref_harvested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # When the ISSN Portal corpus harvester last stored this journal's
    # ISSN-L record (harvest/issn_portal.py). Drives the incremental
    # venue fusion like the other per-source stamps.
    issn_portal_checked_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # Jisc Open Policy Finder journal canon (harvest/jisc_opf.py + normalizer):
    # same tri-state convention as DOAJ — NULL = never swept, never read as
    # "no policy". jisc_policy is the normalizer-built display object
    # (routes/open_access_prohibited/policy_uri), not the raw record.
    jisc_in_opf: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    jisc_oa_prohibited: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    jisc_sherpa_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jisc_allows_sa_submitted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    jisc_allows_sa_accepted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    jisc_allows_sa_published: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    jisc_embargo_accepted_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jisc_policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    jisc_harvested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # National publication-level registers (harvest/channel_levels.py), full
    # replace per run: jufo_* from the Finnish Publication Forum (level 0-3,
    # id -> the JUFO portal record), hkdir_* from the Norwegian register
    # (level 0/1/2/X, id -> the kanalregister record). Level year is the
    # latest assessment year the register reports for the level. NULL =
    # not listed (or never swept).
    jufo_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    jufo_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jufo_level_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hkdir_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    hkdir_level: Mapped[str | None] = mapped_column(String(3), nullable=True)
    hkdir_level_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    openaire_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    harvested_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    search_vector: Mapped[Any] = mapped_column(
        # Postgres generated columns reject subqueries, so the harvester
        # maintains search_text (title + alternate titles) and this vector
        # derives from it. Declared TSVECTOR explicitly: an untyped column
        # silently lands as varchar and every FTS op fails.
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(search_text, ''))", persisted=True),
        nullable=True,
    )
    # 384-dim bge-small-en-v1.5 text embedding (cleaned title + topics + top
    # cited works), written only by jobs/embed_journals.py; powers the
    # embedding path of similar_journals (services/search.py).
    embedding: Mapped[Any] = mapped_column(Vector(384), nullable=True)
    # sha256 of the text `embedding` was computed from; the embeddings step
    # skips journals whose text is unchanged.
    embedding_text_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    # nextval('journals_ingest_seq') at the last OpenAlex upsert (sweep,
    # delta, refresh, deal seed). Journal-derived steps follow it with a
    # watermark (harvest/follow.py); their own writes never bump it.
    ingest_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    # Host-organisation publisher typing (harvest/journal_host_types.py)
    # for journals the publisher registry cannot label (publisher_id NULL
    # and no mapped Jisc relationship): the OpenAlex source payload's
    # host_organization resolved through the OpenAlex publisher or
    # institution entity to a ROR record. host_ror_types is that record's
    # types; host_wikidata_class is the Wikidata P31-derived class
    # (publisher_types.WIKIDATA_CLASS_LABEL) that overrides a wrong ROR
    # reading for society publishers (IEEE). All NULL = unresolved or not
    # attempted; the service reads them between Jisc and the publisher row.
    host_ror_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_ror_types: Mapped[list[Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    host_wikidata_class: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "host_wikidata_class = ANY (ARRAY['learned_society'::text, "
            "'scholarly_society'::text, 'professional_association'::text, "
            "'university_press'::text, 'publisher'::text])",
            name="ck_journals_host_wikidata_class",
        ),
    )


class ScimagojrMetric(Base):
    """SJR + quartile per ISSN-L x year, stored as published."""

    __tablename__ = "scimagojr_metrics"

    issn_l: Mapped[str] = mapped_column(String(9), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    sjr: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    best_quartile: Mapped[str | None] = mapped_column(Text, nullable=True)
    h_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extras: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


# ── Per-institution journal state + works corpus ────────────────────────────


class JournalFlags(Base):
    """Per-institution denormalized journal state for search and facets.

    Fully materialized (one row per journal per hosted institution) so the
    search path stays a simple indexed join. Refreshed wholesale by
    harvest.denorm after stats / deal-register changes.
    """

    __tablename__ = "journal_flags"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    issn_l: Mapped[str] = mapped_column(
        String(9), ForeignKey("journals.issn_l", ondelete="CASCADE"), primary_key=True
    )
    # The institution's works in this journal (pure_canon primary), the
    # sort key for institution_works and the has_works facet.
    works_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Effective deal coverage for this institution (override-aware).
    deal_covered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Latest-year cap usage reached on ALL effective covering deals;
    # denorm-refreshed, see harvest.denorm.
    deal_cap_reached: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Some work of this journal is diamond per OpenAIRE isInDiamondJournal
    # (second diamond evidence source beside DOAJ; denorm-refreshed).
    openaire_diamond: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Journal's own works inside THIS institution's data window; the >3
    # corpus cutoff reads it (owner decision 2026-10-23).
    works_window_plus: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    # Presentation-excluded for this institution (proceedings-like title,
    # no deal coverage, no institution works); decision 16 in
    # docs/decisions.md.
    browse_excluded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class HomepageCheck(Base):
    """The last link check of one journal homepage URL that a source names
    (harvest/homepage_links.py): the HTTP status after redirects, the URL
    the redirects ended on, or the connection error."""

    __tablename__ = "homepage_checks"

    url: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[int | None] = mapped_column(Integer)
    final_url: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
