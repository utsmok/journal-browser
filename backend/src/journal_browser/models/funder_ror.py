"""FundRef -> ROR funder identity map (harvest/funder_ror_map.py)."""

from datetime import datetime

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class FunderRorMap(Base):
    """Crossref Funder Registry id -> ROR id, indexed from the ROR dump.

    ROR records carry the registry's ids as fundref external ids; this
    table is the lookup that keeps fundref usable as an alias while ROR
    becomes the canonical funder key (Crossref is replacing Funder
    Registry ids with ROR ids). The same harvest backfills the ror
    columns of jisc_funders and openalex_funders from here, so funder
    links and lookups join on ROR first.
    """

    __tablename__ = "funder_ror_map"

    # Bare FundRef number ("100009795").
    fundref: Mapped[str] = mapped_column(Text, primary_key=True)
    # Bare lowercase ROR id ("04ad7pn51") of the organization carrying it.
    ror: Mapped[str] = mapped_column(Text, nullable=False)
    # ROR display name, for the ops report only.
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()
