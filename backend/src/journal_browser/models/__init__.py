"""Database schema: harvest bookkeeping, landing store, and domain tables.

Landing store (ut-metadata pattern): payload versions in `source_records`
(content-hash versioned, append-only) plus file-level raw copies in
`raw_files`. Normalized domain tables are rebuildable from the landing
store; `manual_overrides` survives every re-ingestion.
"""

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
from .harvest import HarvestRun, HarvestState, RawFile, SourceRecord
from .jisc import (
    FunderLink,
    JiscFunder,
    JiscFunderGroup,
    JiscPolicy,
    JiscPublication,
    JiscPublisher,
    JiscRepository,
)
from .journals import Journal, JournalFlags, ScimagojrMetric
from .openaire import OpenaireFunder, OpenaireFunderStream, OpenairePerson
from .openalex import (
    AuthorIdentity,
    FunderAward,
    OpenalexFunder,
    OpenalexWork,
    OpenalexWorkAuthor,
    OpenalexWorkParent,
)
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
from .work_signals import (
    WorkCitationCount,
    WorkCitationFormat,
    WorkFullText,
    WorkRetraction,
)
from .works import WORK_IDENTITY_UQ, OpenaireWorkFacts, Work, WorkFunder, WorkIdentity

__all__ = [
    "NO_PUBLISHER_ID",
    "OUTPUT_SOURCES",
    "OUTPUT_TYPES",
    "READ_DEAL_EVIDENCE",
    "READ_DEAL_KINDS",
    "READ_RULE_TYPES",
    "WORK_IDENTITY_UQ",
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
    "DocEdit",
    "Feedback",
    "FunderAlias",
    "FunderAward",
    "FunderLink",
    "HarvestRun",
    "HarvestState",
    "Institution",
    "InstitutionTrend",
    "InstitutionWorksStats",
    "IssnMap",
    "JiscFunder",
    "JiscFunderGroup",
    "JiscPolicy",
    "JiscPublication",
    "JiscPublisher",
    "JiscRepository",
    "Journal",
    "JournalApcAggregate",
    "JournalFlags",
    "Limitation",
    "ManualOverride",
    "OpenaireFunder",
    "OpenaireFunderStream",
    "OpenairePerson",
    "OpenaireWorkFacts",
    "OpenalexFunder",
    "OpenalexPublisher",
    "OpenalexWork",
    "OpenalexWorkAuthor",
    "OpenalexWorkParent",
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
