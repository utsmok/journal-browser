"""Database schema: harvest bookkeeping, landing store, and domain tables.

Landing store (ut-metadata pattern): payload versions in `source_records`
(content-hash versioned, append-only) plus file-level raw copies in
`raw_files`. Normalized domain tables are rebuildable from the landing
store; `manual_overrides` survives every re-ingestion.
"""

from .ai_policy import AiPolicy
from .app_data import (
    CacheEpoch,
    CacheStore,
    DocEdit,
    Feedback,
    Limitation,
    ManualOverride,
    StatusChangeLog,
    UsageEvent,
)
from .archives import ARCHIVE_SOURCES, JournalArchive
from .authors import Author, AuthorWork
from .base import Base, _tstamp
from .cited import (
    NO_PUBLISHER_ID,
    CitedReferenceFact,
    CitedReferenceRollup,
    CitedWork,
    CitedWorkUnit,
    CitingWorkRef,
    WorkReference,
)
from .collaborations import FunderAlias, PartnerInstitution, WorkPartner
from .deals import Deal, DealInstitution, DealJournal
from .evidence import ApcEvidence, InstitutionTrend, InstitutionWorksStats, JournalApcAggregate
from .funder_ror import FunderRorMap
from .harvest import HarvestRun, HarvestState, RawFile, SourceRecord
from .jct import JctCalculation
from .jisc import (
    FunderComplianceAnswer,
    FunderLink,
    JiscFunder,
    JiscFunderGroup,
    JiscPolicy,
    JiscPublication,
    JiscPublisher,
    JiscRepository,
)
from .journal_integrity import DoajWithdrawal, HijackedJournalEntry, JournalIntegrity
from .journals import HomepageCheck, Journal, JournalFlags, ScimagojrMetric
from .mapper import (
    MapperArtifact,
    MapperCitationEdge,
    MapperExpansion,
    MapperJob,
    MapperProject,
    MapperProjectEvent,
    MapperProjectPaper,
    MapperRequest,
    MapperTopicLink,
    MapperWork,
)
from .openaire import (
    OpenaireEnriched,
    OpenaireFunder,
    OpenaireFunderStream,
    OpenairePerson,
    OpenaireWorkLink,
)
from .openalex import (
    AuthorIdentity,
    FunderAward,
    OpenalexFunder,
    OpenalexWork,
    OpenalexWorkAuthor,
    OpenalexWorkParent,
)
from .opindx import OpindxJournal
from .orcid import (
    AuthorOrcidCandidate,
    AuthorOrcidEmployment,
    AuthorOrcidRecord,
    AuthorOrcidWork,
)
from .people import PeopleUtwentePerson, PeopleUtwentePersonOrg
from .pure import PureOrg, PureOrgParent, PurePerson, PurePersonOrg, WorkPureAuthor
from .read_deals import READ_DEAL_EVIDENCE, READ_DEAL_KINDS, READ_RULE_TYPES, ReadDeal, ReadDealRule
from .reference import Institution, IssnMap, OpenalexPublisher, Publisher
from .research_outputs import (
    OUTPUT_SOURCES,
    OUTPUT_TYPES,
    ResearchOutput,
    ResearchOutputAuthor,
    WorkResearchLink,
)
from .scope_tags import JournalScopeTag
from .work_signals import (
    WorkCitationCount,
    WorkCitationFormat,
    WorkFullText,
    WorkRetraction,
)
from .works import WORK_IDENTITY_UQ, OpenaireWorkFacts, Work, WorkFunder, WorkIdentity

__all__ = [
    "ARCHIVE_SOURCES",
    "NO_PUBLISHER_ID",
    "OUTPUT_SOURCES",
    "OUTPUT_TYPES",
    "READ_DEAL_EVIDENCE",
    "READ_DEAL_KINDS",
    "READ_RULE_TYPES",
    "WORK_IDENTITY_UQ",
    "AiPolicy",
    "ApcEvidence",
    "Author",
    "AuthorIdentity",
    "AuthorOrcidCandidate",
    "AuthorOrcidEmployment",
    "AuthorOrcidRecord",
    "AuthorOrcidWork",
    "AuthorWork",
    "Base",
    "CacheEpoch",
    "CacheStore",
    "CitedReferenceFact",
    "CitedReferenceRollup",
    "CitedWork",
    "CitedWorkUnit",
    "CitingWorkRef",
    "Deal",
    "DealInstitution",
    "DealJournal",
    "DoajWithdrawal",
    "DocEdit",
    "Feedback",
    "FunderAlias",
    "FunderAward",
    "FunderComplianceAnswer",
    "FunderLink",
    "FunderRorMap",
    "HarvestRun",
    "HarvestState",
    "HijackedJournalEntry",
    "HomepageCheck",
    "Institution",
    "InstitutionTrend",
    "InstitutionWorksStats",
    "IssnMap",
    "JctCalculation",
    "JiscFunder",
    "JiscFunderGroup",
    "JiscPolicy",
    "JiscPublication",
    "JiscPublisher",
    "JiscRepository",
    "Journal",
    "JournalApcAggregate",
    "JournalArchive",
    "JournalFlags",
    "JournalIntegrity",
    "JournalScopeTag",
    "Limitation",
    "ManualOverride",
    "MapperArtifact",
    "MapperCitationEdge",
    "MapperExpansion",
    "MapperJob",
    "MapperProject",
    "MapperProjectEvent",
    "MapperProjectPaper",
    "MapperRequest",
    "MapperTopicLink",
    "MapperWork",
    "OpenaireEnriched",
    "OpenaireFunder",
    "OpenaireFunderStream",
    "OpenairePerson",
    "OpenaireWorkFacts",
    "OpenaireWorkLink",
    "OpenalexFunder",
    "OpenalexPublisher",
    "OpenalexWork",
    "OpenalexWorkAuthor",
    "OpenalexWorkParent",
    "OpindxJournal",
    "PartnerInstitution",
    "PeopleUtwentePerson",
    "PeopleUtwentePersonOrg",
    "Publisher",
    "PureOrg",
    "PureOrgParent",
    "PurePerson",
    "PurePersonOrg",
    "RawFile",
    "ReadDeal",
    "ReadDealRule",
    "ResearchOutput",
    "ResearchOutputAuthor",
    "ScimagojrMetric",
    "SourceRecord",
    "StatusChangeLog",
    "UsageEvent",
    "Work",
    "WorkCitationCount",
    "WorkCitationFormat",
    "WorkFullText",
    "WorkFunder",
    "WorkIdentity",
    "WorkPartner",
    "WorkPureAuthor",
    "WorkReference",
    "WorkResearchLink",
    "WorkRetraction",
    "_tstamp",
]
