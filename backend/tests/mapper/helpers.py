"""Helpers for mapper tests: fused bibliocanon works without any HTTP,
and OpenAlex work models to adapt."""

from datetime import UTC, datetime
from typing import Any

from bibliocanon.failures import FailureClass
from bibliocanon.model import Pid
from bibliocanon.resolver import Ask, Resolution, SourceFailure
from bibliocanon.work import Work
from bibliofabric.openalex.models import Work as OpenAlexWork


def oa_work(**overrides: Any) -> OpenAlexWork:
    """One OpenAlex work model, shaped like a search result."""
    fields: dict[str, Any] = {
        "id": "W1234567890",
        "title": "A mapper test work",
        "publication_year": 2023,
        "doi": "10.1234/mapper-test",
        "type": "article",
        "language": "en",
        "is_retracted": False,
        "cited_by_count": 42,
        "abstract_inverted_index": {"mapper": [0], "test": [1]},
        "referenced_works": ["W999000001"],
    }
    fields.update(overrides)
    return OpenAlexWork(**fields)


class FakeCanon:
    """Stands in for bibliocanon Canon: returns prepared fused works, one
    Resolution per requested id, in order."""

    def __init__(self, works: list[Work]) -> None:
        self._works = list(works)
        self.asked: list[list[str]] = []

    async def works(self, ids: Any) -> list[Resolution]:
        requested = list(ids)
        self.asked.append([f"{p.scheme}:{p.value}" for p in requested])
        out = []
        for pid in requested:
            raw = f"{pid.scheme}:{pid.value}"
            for work in self._works:
                schemes = {f"{p.scheme}:{p.value}" for p in (work.identifiers or [])}
                for source, record_ids in (work.records or {}).items():
                    for record_id in record_ids:
                        schemes.add(f"{source}:{record_id}")
                if raw in schemes:
                    out.append(
                        Resolution(
                            query=pid,
                            entity=work,
                            sources_answered=["openalex"],
                            failures=[],
                            asks=[],
                        )
                    )
                    break
            else:
                out.append(
                    Resolution(
                        query=pid,
                        entity=None,
                        sources_answered=[],
                        failures=[
                            SourceFailure(
                                source="openaire",
                                error_type="http_400",
                                message="Unknown filter field",
                                retryable=False,
                                failure_class=FailureClass.CHANGED,
                            )
                        ],
                        asks=[],
                    )
                )
        return out


def make_canon_factory(fake: FakeCanon):
    """The seam works.make_canon is patched with. Absorbs the optional
    `clients=` kwarg the injected-client lookup passes."""

    def _factory(sources: list[str], **_kwargs: Any) -> FakeCanon:
        return fake

    return _factory


def fused_work(**overrides: Any) -> Work:
    """One fused work via the real OpenAlex adapter + fusion, so the
    projection runs against bibliocanon's own output."""
    from datetime import datetime as _dt

    from bibliocanon.adapters.work.openalex import to_record
    from bibliocanon.fusion import fuse

    record = to_record(oa_work(**overrides), fetched_at=_dt.now(UTC))
    from journal_browser.services.mapper import works as mapper_works

    store = mapper_works.canon_store()
    store.add_records([record])
    store.commit()
    out = fuse([record])
    if not isinstance(out[0], Work):
        raise AssertionError("work records fused to a non-work entity")
    return out[0]


def pid_str(pid: Pid) -> str:
    return f"{pid.scheme}:{pid.value}"


def ask(source: str, n: int = 1, *, cached: bool = False) -> Ask:
    """One canon ask for request-log tests."""
    return Ask(
        round=1,
        source=source,
        pids=[Pid(scheme="doi", value=f"10.1234/{i}") for i in range(n)],
        found={},
        not_found=[],
        failures=[],
        started_at=datetime.now(UTC),
        duration_ms=5,
        cached=cached,
    )
