"""Marco's reference-level export: every filtered cited reference on one
row, one Excel workbook (references, per_doi, citing_journals, unmatched,
coverage, about) or the references sheet alone as CSV. The xlsx writer
formats sheet XML by hand and streams it into a zip, so memory stays
bounded whatever the row count (openpyxl's write_only append measured 6x
slower, 2026-12-04). Either export holds at most EXPORT_MAX_REFERENCES
rows: Excel has to open the workbook, and a download of a gigabyte
helps nobody."""

import asyncio
import contextlib
import os
import re
import tempfile
import threading
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, BinaryIO

from fastapi import Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...identifiers import normalize_doi
from ...models import (
    CitedWork,
    Deal,
    Institution,
    Journal,
    OpenalexPublisher,
    Publisher,
    ReadDeal,
    Work,
)
from ...queries import work_type_normalized
from ..csv_export import FLUSH_EVERY, csv_cells, csv_response, safe_filename
from ..export_cache import export_hit, export_keep, export_key
from .citing import (
    _CITING_JOURNAL_FIELDS,
    _citing_journal_cells,
    _citing_journal_rows,
    _doi_works,
    _faculty_map,
    _journal_map,
    coverage_rows,
    match_dois,
)
from .common import _F, _publisher_name_expr, csv_filename
from .filters import CitedFilters, conditions

#: Marco's literal delimiter for the per_doi sheet.
DELIM = " ¦ "

#: Excel's hard cell limit; the journals cell of the per_doi sheet is
#: the only one that can approach it.
CELL_MAX = 32767

#: Most references one Excel workbook holds. The citing years 2022 to
#: 2025 came to 715,000 rows (~133 MB as a workbook), so the cap keeps
#: the workbook under about 150 MB.
EXPORT_MAX_REFERENCES = 750_000

#: Most references one uncompressed CSV export holds (~511 B/row with
#: citing-journal columns, so 250,000 rows stays around ~122 MiB, inside
#: the 100-150 MB ceiling).
EXPORT_MAX_CSV_REFERENCES = 250_000


class ExportTooLarge(Exception):
    """The selection holds more reference rows than one export may hold."""

    def __init__(self, count: int, limit: int = EXPORT_MAX_REFERENCES) -> None:
        super().__init__(f"{count} references, one export holds {limit}")
        self.count = count
        self.limit = limit


XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_REFERENCES_FIELDS = [
    "citing_doi",
    "citing_pure_uuid",
    "citing_title",
    "citing_year",
    "citing_type",
    "citing_journal_title",
    "citing_issn_l",
    "citing_faculties",
    "citing_groups",
    "cited_w_id",
    "cited_doi",
    "cited_title",
    "cited_year",
    "journal_title",
    "issn_l",
    "source_type",
    "publisher",
    "oa_status",
    "publishing_deal",
    "read_access",
]

_PER_DOI_FIELDS = [
    "citing_doi",
    "pure_uuid",
    "title",
    "year",
    "type",
    "journal_title",
    "issn_l",
    "faculties",
    "groups",
    "n_references",
    "n_with_journal",
    "journals",
    "truncated",
]

_COVERAGE_FIELDS = [
    "year",
    "faculty",
    "pure_works",
    "with_doi",
    "openalex_matched",
    "with_references",
    "references",
]

_UNMATCHED_FIELDS = ["doi", "reason"]

_ABOUT_FIELDS = ["topic", "description"]

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def normalize_dois(raw: list[str]) -> list[str]:
    """Bare lower-case DOIs, empty entries dropped, first occurrence kept."""
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        doi = normalize_doi(entry)
        if doi and doi not in seen:
            seen.add(doi)
            out.append(doi)
    return out


# --- streaming xlsx writer ---------------------------------------------------


_CELL_INT = '<c r="%s%d"><v>%d</v></c>'
_CELL_FLOAT = '<c r="%s%d"><v>%r</v></c>'
_CELL_BOOL = '<c r="%s%d" t="b"><v>%d</v></c>'
_CELL_STR = '<c r="%s%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>'
_CELL_SHARED = '<c r="%s%d" t="s"><v>%d</v></c>'


class _Unique(str):
    """Text that occurs once in its sheet, such as a title or a DOI. It
    stays inline: a table entry costs what the cell it replaces cost."""


def _xml_text(value: str) -> str:
    """The text of a cell, escaped for XML. XML 1.0 forbids most control
    characters in text nodes; Excel refuses the sheet when one slips
    through."""
    # isprintable() is a cheap C-level check that covers the control
    # characters we strip; only the rare dirty string pays for the regex.
    if not value.isprintable():
        value = _CONTROL_CHARS.sub("", value)
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cell_xml(value: Any, col: str, row_no: int, shared: Callable[[str], int]) -> str:
    """One cell; `col` is a pre-computed column letter. A plain str goes
    through the shared-string table (`shared` returns its index): the
    journal, publisher, deal and unit names repeat in most rows, and an
    index costs a fraction of the text. An empty text leaves the cell out:
    a spreadsheet counts a cell that holds "" as filled, a blank as empty."""
    t = type(value)
    if t is str:
        if not value:
            return ""
        return _CELL_SHARED % (col, row_no, shared(_xml_text(value)))
    if isinstance(value, str):
        if not value:
            return ""
        return _CELL_STR % (col, row_no, _xml_text(value))
    if value is None:
        return ""
    if t is int:
        return _CELL_INT % (col, row_no, value)
    if t is bool:
        return _CELL_BOOL % (col, row_no, value)
    if t is float:
        return _CELL_FLOAT % (col, row_no, value)
    return _CELL_STR % (col, row_no, _xml_text(str(value)))


def _column_name(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


_CONTENT_TYPES_PARTS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
    '<Default Extension="rels" ContentType='
    '"application/vnd.openxmlformats-package.relationships+xml"/>',
    '<Default Extension="xml" ContentType="application/xml"/>',
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
    'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
    '<Override PartName="/xl/styles.xml" ContentType="application/vnd.'
    'openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
)

_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
    '<borders count="1"><border/></borders>'
    '<cellStyleXfs count="1"><xf/></cellStyleXfs>'
    '<cellXfs count="1"><xf xfId="0"/></cellXfs>'
    "</styleSheet>"
)


class _XlsxWriter:
    """A zip of hand-written sheet parts; rows are formatted into XML
    strings and flushed to the zip member in ~1 MB buffers. A plain str is
    an index into one shared-string table, written when the workbook
    closes, so the table holds only the values that repeat and memory
    stays bounded whatever the row count."""

    def __init__(self, path: str) -> None:
        self._zf = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1)
        self._sheet_names: list[str] = []
        self._file: Any = None
        self._buf: list[str] = []
        self._buf_bytes = 0
        self._row_no = 0
        self._cols: list[str] = []
        self._strings: dict[str, int] = {}
        self._string_refs = 0

    def add_sheet(self, name: str) -> None:
        self._finish_sheet()
        index = len(self._sheet_names) + 1
        self._sheet_names.append(name)
        self._file = self._zf.open(f"xl/worksheets/sheet{index}.xml", "w")
        self._write(
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<sheetData>"
        )
        self._row_no = 0

    def _write(self, text: str) -> None:
        self._buf.append(text)
        self._buf_bytes += len(text)
        if self._buf_bytes >= 1_000_000:
            self._flush()

    def _flush(self) -> None:
        if self._buf:
            self._file.write("".join(self._buf).encode("utf-8"))
            self._buf = []
            self._buf_bytes = 0

    def _shared(self, text: str) -> int:
        """The table index of an escaped cell text, added when new."""
        index = self._strings.get(text)
        if index is None:
            index = self._strings[text] = len(self._strings)
        self._string_refs += 1
        return index

    def row(self, values: list[Any]) -> None:
        self._row_no += 1
        cols = self._cols
        while len(cols) < len(values):
            cols.append(_column_name(len(cols)))
        n = self._row_no
        cells = [_cell_xml(value, cols[i], n, self._shared) for i, value in enumerate(values)]
        self._write(f'<row r="{n}">' + "".join(cells) + "</row>")

    def rows(self, batch: list[list[Any]]) -> None:
        for values in batch:
            self.row(values)

    def _finish_sheet(self) -> None:
        if self._file is None:
            return
        self._write("</sheetData></worksheet>")
        self._flush()
        self._file.close()
        self._file = None

    def _write_shared_strings(self) -> None:
        """xl/sharedStrings.xml: each distinct cell text once, in index
        order."""
        strings = self._strings
        part = self._zf.open("xl/sharedStrings.xml", "w")
        part.write(
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'count="{self._string_refs}" uniqueCount="{len(strings)}">'.encode()
        )
        buf: list[str] = []
        size = 0
        for text in strings:
            buf.append(f'<si><t xml:space="preserve">{text}</t></si>')
            size += len(text) + 34
            if size >= 1_000_000:
                part.write("".join(buf).encode("utf-8"))
                buf = []
                size = 0
        buf.append("</sst>")
        part.write("".join(buf).encode("utf-8"))
        part.close()

    def close(self) -> None:
        self._finish_sheet()
        count = len(self._sheet_names)
        content = list(_CONTENT_TYPES_PARTS)
        for i in range(1, count + 1):
            content.append(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType='
                '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
        if self._strings:
            content.append(
                '<Override PartName="/xl/sharedStrings.xml" ContentType='
                '"application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            )
        content.append("</Types>")
        self._zf.writestr("[Content_Types].xml", "".join(content))
        self._zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        sheets = "".join(
            f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>'
            for i, name in enumerate(self._sheet_names, 1)
        )
        self._zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook '
            'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheets}</sheets></workbook>",
        )
        rels = [
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/'
            f'2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, count + 1)
        ]
        rels.append(
            f'<Relationship Id="rId{count + 1}" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        )
        if self._strings:
            rels.append(
                f'<Relationship Id="rId{count + 2}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                'sharedStrings" Target="sharedStrings.xml"/>'
            )
        self._zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels)
            + "</Relationships>",
        )
        self._zf.writestr("xl/styles.xml", _STYLES_XML)
        if self._strings:
            self._write_shared_strings()
        self._zf.close()

    def abort(self) -> None:
        """Give up on a workbook that failed to build; the caller removes
        its file."""
        if self._file is not None:
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                self._file.close()
            self._file = None
        fp = self._zf.fp
        if fp is not None:
            fp.close()
        self._zf.fp = None


# --- statement ---------------------------------------------------------------


def _reference_conditions(
    institution: Institution, filters: CitedFilters, dois: list[str] | None
) -> list[Any]:
    """The WHERE clause of every reference query: the filters, and when
    DOIs were supplied the citing works they resolve to."""
    conds = list(conditions(institution, filters))
    if dois is not None:
        conds.append(_F.pure_uuid.in_(_doi_works(institution, dois)))
    return conds


async def _refuse_oversized(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    dois: list[str] | None,
    *,
    limit: int | None = None,
) -> None:
    """Count the selection's reference rows and raise ExportTooLarge past
    `limit` (defaulting to EXPORT_MAX_REFERENCES). It runs before the
    export cache is read, so a file kept for a larger selection is never
    sent."""
    cap = EXPORT_MAX_REFERENCES if limit is None else limit
    stmt = (
        select(func.count())
        .select_from(_F)
        .where(*_reference_conditions(institution, filters, dois))
    )
    count = int(await session.scalar(stmt) or 0)
    if count > cap:
        raise ExportTooLarge(count, cap)


def _references_stmt(
    institution: Institution, filters: CitedFilters, dois: list[str] | None
) -> Any:
    """The reference rows, ordered by citing work so the per_doi sheet
    can group them in the same stream. Columns: the _REFERENCES_FIELDS
    prefix, with deal_id and read_deal_id in place of their names."""
    conds = _reference_conditions(institution, filters, dois)
    return (
        select(
            Work.doi_normalized,
            _F.pure_uuid,
            Work.title,
            _F.citing_year,
            work_type_normalized(_F.citing_work_type),
            _F.cited_w_id,
            CitedWork.doi_normalized,
            CitedWork.title,
            _F.publication_year,
            func.coalesce(Journal.title, CitedWork.source_name),
            _F.journal_issn_l,
            _F.source_type,
            _publisher_name_expr(),
            _F.oa_status,
            _F.deal_id,
            _F.read_deal_id,
        )
        .select_from(_F)
        .join(Work, (Work.institution_id == _F.institution_id) & (Work.pure_uuid == _F.pure_uuid))
        .outerjoin(CitedWork, CitedWork.w_id == _F.cited_w_id)
        .outerjoin(Journal, Journal.openalex_id == _F.source_id)
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
        .where(*conds)
        .order_by(_F.pure_uuid, _F.cited_w_id)
    )


async def _name_maps(
    session: AsyncSession, institution: Institution
) -> tuple[dict[int, str], dict[int, str]]:
    """(deal_id -> publishing-deal display name, read_deal_id -> name)."""
    deals = {
        row[0]: (row[1] or row[2] or "")
        for row in await session.execute(
            select(Deal.id, Publisher.name, Deal.consortium).outerjoin(
                Publisher, Publisher.id == Deal.publisher_id
            )
        )
    }
    reads = {row[0]: row[1] for row in await session.execute(select(ReadDeal.id, ReadDeal.name))}
    return deals, reads


# --- row shaping -------------------------------------------------------------


def _reference_row(
    row: Any,
    faculties: tuple[str | None, str | None],
    journal: tuple[str | None, str | None],
    deals: dict[int, str],
    reads: dict[int, str],
) -> list[Any]:
    """One references-sheet row: the statement columns reordered into
    _REFERENCES_FIELDS order, the citing work's journal and units
    inserted after its type, deal_id and read_deal_id replaced by the
    deal names."""
    values = list(row)
    out = [
        *values[:5],
        *journal,
        *faculties,
        *values[5:14],
        deals.get(values[14], "") if values[14] is not None else "",
        reads.get(values[15], "") if values[15] is not None else "",
    ]
    # The cited work's id, DOI and title (cited_w_id to cited_title) occur
    # once per row, so they stay out of the shared-string table.
    for i in (9, 10, 11):
        if out[i] is not None:
            out[i] = _Unique(out[i])
    return out


def _journal_entry(
    journal_title: str | None,
    issn_l: str | None,
    cited_title: str | None,
    cited_doi: str | None,
    cited_w_id: str,
) -> str:
    if journal_title:
        return f"{journal_title} [{issn_l}]" if issn_l else journal_title
    return f"[no source] {cited_title or cited_doi or cited_w_id}"


class _PerDoiGroup:
    """One citing work's per_doi accumulator; rows arrive ordered by
    pure_uuid, so one instance serves a whole run of reference rows."""

    __slots__ = (
        "doi",
        "entries",
        "faculties",
        "groups",
        "issn_l",
        "journal_title",
        "n_references",
        "n_with_journal",
        "pure",
        "title",
        "truncated",
        "type",
        "year",
    )

    def __init__(self) -> None:
        self.pure: str | None = None
        self.doi: str | None = None
        self.title: str | None = None
        self.year: int | None = None
        self.type: str | None = None
        self.journal_title: str | None = None
        self.issn_l: str | None = None
        self.faculties: str | None = None
        self.groups: str | None = None
        self.entries: list[str] = []
        self.n_references = 0
        self.n_with_journal = 0
        self.truncated = False

    def add(
        self,
        row: Any,
        faculties: tuple[str | None, str | None],
        journal: tuple[str | None, str | None],
    ) -> None:
        self.doi = row[0]
        self.pure = row[1]
        self.title = row[2]
        self.year = row[3]
        self.type = row[4]
        self.journal_title, self.issn_l = journal
        self.faculties, self.groups = faculties
        self.n_references += 1
        entry = _journal_entry(row[9], row[10], row[7], row[6], row[5])
        if row[9]:
            self.n_with_journal += 1
        if self.entries:
            if len(DELIM.join(self.entries)) + len(DELIM) + len(entry) > CELL_MAX:
                self.truncated = True
                return
        elif len(entry) > CELL_MAX:
            entry = entry[:CELL_MAX]
            self.truncated = True
        self.entries.append(entry)

    def as_row(self) -> list[Any]:
        return [
            self.doi,
            self.pure,
            self.title,
            self.year,
            self.type,
            self.journal_title,
            self.issn_l,
            self.faculties,
            self.groups,
            self.n_references,
            self.n_with_journal,
            _Unique(DELIM.join(self.entries)),
            self.truncated,
        ]


def _fmt_bound_range(label: str, bounds: tuple[int, int]) -> str:
    lo, hi = bounds
    if lo <= -(10**5) and hi >= 10**5:
        return f"{label} any"
    if lo <= -(10**5):
        return f"{label} up to {hi}"
    if hi >= 10**5:
        return f"{label} {lo} onward"
    return f"{label} {lo}" if lo == hi else f"{label} {lo} to {hi}"


def _about_rows(
    institution: Institution, filters: CitedFilters, dois: list[str] | None
) -> list[list[str]]:
    filter_bits = [_fmt_bound_range("citing years", filters.year_range)]
    if filters.units:
        filter_bits.append(f"units at {filters.level} level: {'|'.join(filters.units)}")
    if filters.kinds:
        filter_bits.append(f"kinds {'|'.join(filters.kinds)}")
    if filters.ctypes:
        filter_bits.append(f"citing types {'|'.join(filters.ctypes)}")
    if filters.wtypes:
        filter_bits.append(f"cited types {'|'.join(filters.wtypes)}")
    if filters.stypes:
        filter_bits.append(f"source types {'|'.join(filters.stypes)}")
    if filters.pub_years:
        filter_bits.append(_fmt_bound_range("publication years", filters.pub_years))
    if filters.ages:
        filter_bits.append(_fmt_bound_range("reference age", filters.ages))
    if filters.oa:
        filter_bits.append(f"OA {'|'.join(filters.oa)}")
    if filters.pubs:
        filter_bits.append(f"publishers {'|'.join(p or 'unknown' for p in filters.pubs)}")
    if filters.imprints:
        filter_bits.append(f"imprints {'|'.join(i or 'unknown' for i in filters.imprints)}")
    if filters.sources:
        filter_bits.append(f"sources {'|'.join(s or 'unknown' for s in filters.sources)}")
    if filters.lics:
        filter_bits.append(f"licenses {'|'.join(lic or 'none' for lic in filters.lics)}")
    if filters.fields:
        filter_bits.append(f"fields {'|'.join(filters.fields)}")
    if filters.langs:
        filter_bits.append(f"languages {'|'.join(filters.langs)}")
    if filters.deal:
        filter_bits.append(f"deal {filters.deal}")
    if filters.read:
        filter_bits.append(f"read access {filters.read}")
    if filters.need != ("closed",):
        filter_bits.append(f"access needed {'|'.join(filters.need)}")
    if dois is not None:
        filter_bits.append("restricted to a supplied DOI list")
    return [
        [
            "references sheet",
            "One row per reference: a citing UT work (DOI and Pure uuid) citing one cited "
            "work. citing_* columns describe the citing work, its journal included; the "
            "rest describe the cited work.",
        ],
        [
            "per_doi sheet",
            "One row per citing work. journal_title and issn_l name the journal the citing "
            "work appeared in. journals lists every reference's journal in the same order "
            "as the references sheet, entries separated by the delimiter ' ¦ ' (broken bar "
            "with spaces); each entry is 'Title [ISSN-L]', or '[no source] title-or-DOI' "
            "when OpenAlex knows no journal for the reference. A long list is cut below "
            "Excel's 32767-character cell limit and the truncated column says so.",
        ],
        [
            "citing_journal_title, citing_issn_l",
            "The journal the citing UT work appeared in. issn_l is the journal's ISSN-L "
            "from the journal catalogue. A conference paper or chapter without a journal "
            "ISSN-L carries the name of its OpenAlex source (the proceedings or book "
            "series) and an empty ISSN-L. Publications with neither, such as preprints and "
            "reports, leave both cells empty.",
        ],
        [
            "citing_journals sheet",
            "One row per journal of the citing works, most citing works first, with the UT "
            "works it holds, their references, references per work, distinct cited "
            "journals, and the share of references that a current read agreement covers. "
            "Works without a journal ISSN-L are grouped by the name of their OpenAlex "
            "source; works with neither share the row '[no journal]'.",
        ],
        [
            "reference order",
            "References within one work are ordered by cited-work id; OpenAlex's original "
            "reference order is not stored.",
        ],
        [
            "unmatched sheet",
            "Only when a DOI list was supplied: each supplied DOI that produced no reference "
            "rows, with a reason. not_in_pure: the DOI is not in Pure. no_openalex_match: the "
            "Pure work was never matched to an OpenAlex record. no_references: OpenAlex lists "
            "no references for it. outside_filters: it has references but they fall outside "
            "the filters.",
        ],
        [
            "coverage sheet",
            "Per citing year (per faculty when a faculty filter is set): how many active Pure "
            "works of the harvested types exist, how many carry a DOI, how many matched "
            "OpenAlex, how many have a reference list, and how many references were harvested.",
        ],
        [
            "publishing_deal",
            "The current publishing deal that covers the cited work's journal (deal publisher "
            "name), empty otherwise.",
        ],
        [
            "read_access",
            "The current read agreement that covers the cited work, empty otherwise. "
            "Read access is tracked separately from publishing deals.",
        ],
        ["filters applied", "; ".join(filter_bits) + f"; clean={filters.clean}, own={filters.own}"],
        [
            "data date",
            "Downloaded from the Open Journal Browser; the data reflects the harvest that was "
            "current at download time.",
        ],
        [
            "caveats",
            "OpenAlex reference lists cover about 94% of Crossref's open references where "
            "Crossref has them; works without reference lists contribute none. Journal titles "
            "come from OpenAlex and may differ from Pure's spellings.",
        ],
        [
            "size limit",
            f"The Excel workbook holds at most {EXPORT_MAX_REFERENCES:,} references and the CSV "
            f"holds at most {EXPORT_MAX_CSV_REFERENCES:,} references. A larger selection is not "
            "exported: narrow the citing years or the units.",
        ],
    ]


# --- exports -----------------------------------------------------------------


async def _stream_reference_rows(
    session: AsyncSession,
    stmt: Any,
    names: dict[str, tuple[str | None, str | None]],
    journals: dict[str, tuple[str | None, str | None]],
    sink: Callable[
        [list[tuple[Any, tuple[str | None, str | None], tuple[str | None, str | None]]]],
        Awaitable[None],
    ],
) -> None:
    """Stream the reference rows from a server-side cursor in FLUSH_EVERY
    partitions on the event loop, handing each partition to `await sink(batch)`."""
    result = await session.stream(stmt.execution_options(yield_per=FLUSH_EVERY))
    try:
        async for partition in result.partitions(FLUSH_EVERY):
            batch = [
                (row, names.get(row[1], (None, None)), journals.get(row[1], (None, None)))
                for row in partition
            ]
            if batch:
                await sink(batch)
    finally:
        await result.close()


async def references_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    dois: list[str] | None = None,
) -> Response:
    """The references sheet as streamed CSV, kept as a file after the
    first download (export_cache.py)."""
    await _refuse_oversized(
        session,
        institution,
        filters,
        dois,
        limit=min(EXPORT_MAX_CSV_REFERENCES, EXPORT_MAX_REFERENCES),
    )
    key = await export_key(session, "cited-references", institution.id, filters, dois)
    kept = await export_hit(key, csv_filename(institution, "cited-references"))
    if kept is not None:
        return kept
    deals, reads = await _name_maps(session, institution)
    names = await _faculty_map(session, institution)
    journals = await _journal_map(session, institution)
    stmt = _references_stmt(institution, filters, dois)

    async def _lines() -> AsyncIterator[list[str]]:
        result = await session.stream(stmt.execution_options(yield_per=FLUSH_EVERY))
        try:
            async for partition in result.partitions(FLUSH_EVERY):
                for row in partition:
                    faculties = names.get(row[1], (None, None))
                    journal = journals.get(row[1], (None, None))
                    yield csv_cells(_reference_row(row, faculties, journal, deals, reads))
        finally:
            await result.close()

    return export_keep(
        key,
        csv_response(csv_filename(institution, "cited-references"), _lines(), _REFERENCES_FIELDS),
    )


def _create_xlsx_temp() -> str:
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    return path


def _abort_xlsx(book: _XlsxWriter | None, path: str) -> None:
    if book is not None:
        book.abort()
    with contextlib.suppress(OSError):
        os.unlink(path)


def _open_binary(path: str) -> BinaryIO:
    return open(path, "rb")


def _close_and_unlink(fh: BinaryIO | None, path: str) -> None:
    if fh is not None:
        with contextlib.suppress(OSError):
            fh.close()
    with contextlib.suppress(OSError):
        os.unlink(path)


async def _build_xlsx(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    dois: list[str] | None,
) -> str:
    """Build the workbook in a temp file; returns the path."""
    deals, reads = await _name_maps(session, institution)
    names = await _faculty_map(session, institution)
    journals = await _journal_map(session, institution)
    path = await asyncio.to_thread(_create_xlsx_temp)
    lock = threading.Lock()

    async def _on_book(fn: Callable[..., Any], *args: Any) -> Any:
        def _run() -> Any:
            with lock:
                return fn(*args)

        return await asyncio.to_thread(_run)

    book: _XlsxWriter | None = None
    try:
        book = await _on_book(_XlsxWriter, path)
        await _on_book(book.add_sheet, "references")
        await _on_book(book.rows, [_REFERENCES_FIELDS])
        stmt = _references_stmt(institution, filters, dois)

        async def _write_references(
            partition: list[
                tuple[Any, tuple[str | None, str | None], tuple[str | None, str | None]]
            ],
        ) -> None:
            batch = [
                _reference_row(row, faculties, journal, deals, reads)
                for row, faculties, journal in partition
            ]
            await _on_book(book.rows, batch)

        await _stream_reference_rows(session, stmt, names, journals, _write_references)

        # Second pass for the per-DOI sheet: groups close when the next
        # citing work starts, and those rows belong on another sheet.
        await _on_book(book.add_sheet, "per_doi")
        await _on_book(book.rows, [_PER_DOI_FIELDS])
        group = _PerDoiGroup()

        async def _write_per_doi(
            partition: list[
                tuple[Any, tuple[str | None, str | None], tuple[str | None, str | None]]
            ],
        ) -> None:
            nonlocal group
            batch: list[list[Any]] = []
            for row, faculties, journal in partition:
                if group.pure is not None and row[1] != group.pure:
                    batch.append(group.as_row())
                    group = _PerDoiGroup()
                group.add(row, faculties, journal)
            if batch:
                await _on_book(book.rows, batch)

        await _stream_reference_rows(session, stmt, names, journals, _write_per_doi)
        if group.pure is not None:
            await _on_book(book.rows, [group.as_row()])

        await _on_book(book.add_sheet, "citing_journals")
        summary = await _citing_journal_rows(session, institution, filters, dois)
        await _on_book(book.rows, [_CITING_JOURNAL_FIELDS, *_citing_journal_cells(summary)])

        if dois is not None:
            await _on_book(book.add_sheet, "unmatched")
            matches = await match_dois(session, institution, filters, dois)
            unmatched_rows = [[m.doi, m.status] for m in matches.rows if m.status != "ok"]
            await _on_book(book.rows, [_UNMATCHED_FIELDS, *unmatched_rows])

        await _on_book(book.add_sheet, "coverage")
        coverage = await coverage_rows(session, institution, filters)
        cov_rows = [
            [
                cov.year,
                cov.faculty,
                cov.pure_works,
                cov.with_doi,
                cov.openalex_matched,
                cov.with_references,
                cov.references,
            ]
            for cov in coverage.rows
        ]
        await _on_book(book.rows, [_COVERAGE_FIELDS, *cov_rows])

        await _on_book(book.add_sheet, "about")
        await _on_book(book.rows, [_ABOUT_FIELDS, *_about_rows(institution, filters, dois)])
        await _on_book(book.close)
    except BaseException:
        # The file is large; a failed build must not leave it behind.
        await _on_book(_abort_xlsx, book, path)
        raise
    return path


def _xlsx_response(filename: str, path: str) -> StreamingResponse:
    async def _chunks() -> AsyncIterator[bytes]:
        fh: BinaryIO | None = None
        try:
            fh = await asyncio.to_thread(_open_binary, path)
            while chunk := await asyncio.to_thread(fh.read, 1024 * 1024):
                yield chunk
        finally:
            await asyncio.to_thread(_close_and_unlink, fh, path)

    return StreamingResponse(
        _chunks(),
        media_type=XLSX_MEDIA,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def references_xlsx(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    dois: list[str] | None = None,
) -> Response:
    """The workbook (references, per_doi, citing_journals, unmatched,
    coverage, about), kept as a file after the first download."""
    await _refuse_oversized(session, institution, filters, dois)
    key = await export_key(session, "cited-references-xlsx", institution.id, filters, dois)
    filename = f"{safe_filename(institution.code or 'cited')}-references.xlsx"
    kept = await export_hit(key, filename, media_type=XLSX_MEDIA)
    if kept is not None:
        return kept
    path = await _build_xlsx(session, institution, filters, dois)
    return export_keep(key, _xlsx_response(filename, path))
