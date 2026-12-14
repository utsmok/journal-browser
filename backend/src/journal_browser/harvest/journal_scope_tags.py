"""GLiClass zero-shot scope tagging for journals.

The pilot (docs/dev/gliclass-scope-pilot.md) scored 24 scope labels over
2,000 journals with knowledgator/gliclass-modern-base-v3.0 and judged
every label's spot-check. The ten subject labels whose judged precision
reached 0.8 ship as facet values; the policy-type labels (replication
studies, data sharing, ...) missed the bar because title, topics and DOAJ
subjects carry no aims-and-scope prose, and stay out of SCOPE_LABELS.

The model needs torch, which lives in the optional `scope-tags`
dependency group; this module imports gliclass lazily so the rest of the
backend never touches it. Text per journal mirrors the pilot exactly:
title, the top five OpenAlex topic names, the topic subfields, and the
stored DOAJ subjects/keywords.
"""

from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Journal, JournalScopeTag

MODEL_NAME = "knowledgator/gliclass-modern-base-v3.0"
MODEL_REVISION = "ac369222ca4375ca66ebaf7fb5220f223514c035"

#: Shipped label -> sigmoid threshold. A judged sample of 15 journals per
#: label and score band (2026-12-13, 585 tags) set these: below 0.9 most
#: labels were right for only 3 to 11 of 15 journals, while social sciences
#: and medical held 10 to 14 of 15 down to 0.5. Public health tagged
#: clinical journals (urology, radiology) up to 0.97, and mathematics read
#: Indonesian education titles ("Pendidikan") as maths even at 0.97.
SCOPE_LABELS: dict[str, float] = {
    "archaeology": 0.9,
    "economics journal": 0.9,
    "education research": 0.9,
    "engineering journal": 0.95,
    "environmental science": 0.95,
    "humanities journal": 0.9,
    "mathematics journal": 0.97,
    "medical journal": 0.5,
    "public health": 0.97,
    "social sciences journal": 0.5,
}


def scope_text(title: str, topics: Any, doaj_subjects: Any) -> str:
    """The classified text for one journal (identical to the pilot's)."""
    parts = [title.strip()]
    topic_list = topics if isinstance(topics, list) else []
    topic_names = [
        t.get("display_name")
        for t in topic_list[:5]
        if isinstance(t, dict) and t.get("display_name")
    ]
    subfields = sorted(
        {t.get("subfield") for t in topic_list[:10] if isinstance(t, dict) and t.get("subfield")}
    )
    if topic_names:
        parts.append("Topics: " + "; ".join(topic_names))
    if subfields:
        parts.append("Fields: " + "; ".join(subfields))
    subs = doaj_subjects if isinstance(doaj_subjects, list) else []
    if subs:
        parts.append(
            "Subjects and keywords: " + "; ".join(s for s in subs[:15] if isinstance(s, str))
        )
    return ". ".join(p for p in parts if p)[:1500]


async def write_scores(
    session: AsyncSession,
    rows: list[tuple[str, str, float]],
    *,
    issns: list[str] | None = None,
) -> int:
    """Replace the tag set with ``rows`` ((issn_l, label, score)).

    When ``issns`` is given (a `--limit` slice), only those journals are
    cleared before re-inserting, so existing tags on untouched journals
    survive; when omitted, the full table is replaced in one transaction.
    Returns the number of rows written.
    """
    if issns is not None:
        if issns:
            await session.execute(delete(JournalScopeTag).where(JournalScopeTag.issn_l.in_(issns)))
    else:
        await session.execute(delete(JournalScopeTag))
    now = datetime.now(UTC)
    payloads = [
        {
            "issn_l": issn,
            "label": label,
            "score": score,
            "model": MODEL_NAME,
            "model_revision": MODEL_REVISION,
            "tagged_at": now,
        }
        for issn, label, score in rows
    ]
    for at in range(0, len(payloads), 2000):
        await session.execute(
            pg_insert(cast(Any, JournalScopeTag.__table__)).values(payloads[at : at + 2000])
        )
    return len(rows)


async def tag_journals(
    session: AsyncSession,
    *,
    device: str = "cpu",
    batch_size: int = 16,
    threads: int | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Score every journal's scope text against SCOPE_LABELS and store the
    rows. Fails by naming its step ("load journals", "load model",
    "score", "write")."""
    step = "load journals"
    try:
        journals = (
            await session.execute(
                select(Journal.issn_l, Journal.title, Journal.topics, Journal.doaj_subjects)
                .where(
                    Journal.type == "journal",
                    Journal.issn_l.is_not(None),
                    Journal.title.is_not(None),
                )
                .order_by(Journal.issn_l)
            )
        ).all()
        if limit is not None:
            journals = journals[:limit]
        if not journals:
            raise RuntimeError("nothing to tag")

        step = "load model"
        import torch

        if threads:
            torch.set_num_threads(threads)
        from gliclass import GLiClassModel, ZeroShotClassificationPipeline
        from transformers import AutoTokenizer

        model = GLiClassModel.from_pretrained(MODEL_NAME, revision=MODEL_REVISION).to(device).eval()
        tokenizer = AutoTokenizer.from_pretrained(
            MODEL_NAME, revision=MODEL_REVISION, add_prefix_space=True
        )
        pipe = ZeroShotClassificationPipeline(
            model=model,
            tokenizer=tokenizer,
            max_classes=len(SCOPE_LABELS),
            max_length=1024,
            classification_type="multi-label",
            device=device,
            progress_bar=False,
        )
        labels = list(SCOPE_LABELS)

        step = "score"
        texts = [scope_text(j.title, j.topics, j.doaj_subjects) for j in journals]
        results = pipe(texts, labels, threshold=0.0, batch_size=batch_size)

        step = "write"
        rows: list[tuple[str, str, float]] = []
        for journal, res in zip(journals, results, strict=True):
            scores = {item["label"]: float(item["score"]) for item in res}
            for label, threshold in SCOPE_LABELS.items():
                score = scores.get(label, 0.0)
                if score >= threshold:
                    rows.append((journal.issn_l, label, score))
        written = await write_scores(
            session,
            rows,
            issns=[j.issn_l for j in journals] if limit is not None else None,
        )
    except Exception as exc:
        raise RuntimeError(f"tag_journals: {step} failed: {exc}") from exc
    return {
        "journals": len(journals),
        "rows_written": written,
        "journals_tagged": len({row[0] for row in rows}),
        "model": MODEL_NAME,
        "revision": MODEL_REVISION,
    }
