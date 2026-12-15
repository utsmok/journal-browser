"""Institution view data from the Pure tables.

Everything here is a read-only SELECT over the institution's harvested
Pure data (works, work_pure_authors, pure_orgs, work_partners,
work_funders, journals). The people join is the corrected one from the
Luuk review: the author's affiliation orgs are joined INNER, filtered to
org_type = 'department', so external co-authors can never be counted as
home-institution staff (the LEFT JOIN bug credited 904 externals; the
fix kept 121 department members). Reuse it; never rebuild a variant.
"""

from typing import Any

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import Institution


async def resolve(session: AsyncSession, code: str | None) -> Institution | None:
    """The institution row for a project's institution_code."""
    if not code:
        return None
    result = await session.execute(select(Institution).where(Institution.code == code))
    return result.scalar_one_or_none()


def _sql_in(values: list[str]) -> str:
    return ",".join("'" + str(v).lower().replace("'", "''") + "'" for v in values)


async def people_by_doi(
    session: AsyncSession, institution_id: int, dois: list[str]
) -> dict[str, list[dict[str, str]]]:
    """DOI -> [{id, name, group}] for genuine home-institution authors:
    the corrected inner join over the work's department affiliations."""
    if not dois:
        return {}
    sql = text("""
        SELECT DISTINCT lower(w.doi_normalized) AS doi, a.person_uuid,
               trim(coalesce(a.first_names || ' ', '') || coalesce(a.family_names, '')) AS name,
               o.name AS group_name
        FROM works w
        JOIN work_pure_authors a ON a.institution_id = w.institution_id
             AND a.work_pure_uuid = w.pure_uuid
        JOIN lateral jsonb_array_elements_text(a.affiliations) aff(uuid) ON true
        JOIN pure_orgs o ON o.institution_id = w.institution_id AND o.uuid = aff.uuid
             AND o.org_type = 'department'
        WHERE w.institution_id = :inst
          AND lower(w.doi_normalized) IN :dois
    """).bindparams(bindparam("dois", expanding=True))
    result = await session.execute(sql, {"inst": institution_id, "dois": [d.lower() for d in dois]})
    out: dict[str, list[dict[str, str]]] = {}
    for doi, person_id, name, group in result.all():
        if not (person_id and name and group):
            continue
        out.setdefault(doi, []).append(
            {"id": person_id, "name": name.strip(), "group": group.strip()}
        )
    return out


async def ecosystem(
    session: AsyncSession, institution_id: int, dois_by_paper: dict[str, list[str]]
) -> dict[str, list[dict[str, Any]]]:
    """Home-institution collaborators, funders and journals behind the
    map's home papers (the Luuk partner/funder/journal queries, reused)."""
    dois = sorted(dois_by_paper)
    if not dois:
        return {"partners": [], "funders": [], "journals": []}
    in_dois = _sql_in(dois)

    def _paper_ids(joined_dois: str | None) -> list[str]:
        ids: list[str] = []
        for doi in sorted({d for d in (joined_dois or "").split("|") if d}):
            ids.extend(dois_by_paper.get(doi, []))
        return sorted(set(ids))

    partners = (
        await session.execute(
            text(f"""
        SELECT p.ror, p.name, coalesce(p.country_code, '') AS country,
               coalesce(p.org_type, '') AS org_type,
               string_agg(DISTINCT lower(w.doi_normalized), '|') AS dois
        FROM works w
        JOIN work_partners wp ON wp.institution_id = w.institution_id
             AND wp.work_pure_uuid = w.pure_uuid
        JOIN partner_institutions p ON p.ror = wp.partner_ror
        WHERE w.institution_id = :inst AND lower(w.doi_normalized) IN ({in_dois})
        GROUP BY p.ror, p.name, p.country_code, p.org_type
        ORDER BY count(DISTINCT w.pure_uuid) DESC, p.name
        LIMIT 20
    """),
            {"inst": institution_id},
        )
    ).all()

    funders = (
        await session.execute(
            text(f"""
        SELECT wf.funder_openalex_id,
               coalesce(min(jf.name), max(wf.funder_name)) AS name,
               string_agg(DISTINCT lower(w.doi_normalized), '|') AS dois
        FROM works w
        JOIN work_funders wf ON wf.institution_id = w.institution_id
             AND wf.pure_uuid = w.pure_uuid
        LEFT JOIN funder_links fl ON fl.source = 'openalex'
             AND fl.source_id = wf.funder_openalex_id
        LEFT JOIN jisc_funders jf ON jf.id = fl.funder_id
        WHERE w.institution_id = :inst AND lower(w.doi_normalized) IN ({in_dois})
          AND wf.funder_openalex_id IS NOT NULL
        GROUP BY wf.funder_openalex_id
        ORDER BY count(DISTINCT w.pure_uuid) DESC
        LIMIT 15
    """),
            {"inst": institution_id},
        )
    ).all()

    journals = (
        await session.execute(
            text(f"""
        SELECT j.issn_l, j.title,
               coalesce(j.publisher_canonical, j.publisher_name, '') AS publisher,
               coalesce(j.latest_quartile, '') AS quartile,
               string_agg(DISTINCT lower(w.doi_normalized), '|') AS dois
        FROM works w
        JOIN journals j ON j.issn_l = w.journal_issn_l
        WHERE w.institution_id = :inst AND lower(w.doi_normalized) IN ({in_dois})
        GROUP BY j.issn_l, j.title, publisher, quartile
        ORDER BY count(DISTINCT w.pure_uuid) DESC, j.title
        LIMIT 15
    """),
            {"inst": institution_id},
        )
    ).all()

    return {
        "partners": [
            {
                "ror": ror,
                "name": name,
                "country": country,
                "orgType": org_type,
                "count": len(_paper_ids(dois_agg)),
                "papers": _paper_ids(dois_agg),
            }
            for ror, name, country, org_type, dois_agg in partners
        ],
        "funders": [
            {
                "openalexId": openalex_id,
                "name": name,
                "count": len(_paper_ids(dois_agg)),
                "papers": _paper_ids(dois_agg),
            }
            for openalex_id, name, dois_agg in funders
        ],
        "journals": [
            {
                "issnL": issn_l,
                "title": title,
                "publisher": publisher,
                "quartile": quartile or None,
                "count": len(_paper_ids(dois_agg)),
                "papers": _paper_ids(dois_agg),
            }
            for issn_l, title, publisher, quartile, dois_agg in journals
        ],
    }


async def domain_dois(
    session: AsyncSession,
    institution_id: int,
    *,
    groups: list[str],
    pattern: str,
    extra_dois: list[str] | None = None,
) -> list[str]:
    """DOIs of the institution's Pure works in the map's domain: the
    department allow-list plus a title regex (the Luuk pure-domain
    query), plus any landmark DOIs the spec pins."""
    result = await session.execute(
        text("""
        SELECT DISTINCT lower(w.doi_normalized)
        FROM works w
        JOIN work_pure_authors a ON a.institution_id = w.institution_id
             AND a.work_pure_uuid = w.pure_uuid
        JOIN pure_orgs o ON o.institution_id = w.institution_id
             AND a.affiliations ? o.uuid AND o.org_type = 'department'
        WHERE w.institution_id = :inst
          AND w.doi_normalized IS NOT NULL
          AND o.name = ANY(:groups)
          AND w.title ~ :pattern
    """),
        {"inst": institution_id, "groups": groups, "pattern": pattern},
    )
    dois = {row[0] for row in result.all()}
    dois |= {d.lower() for d in extra_dois or []}
    return sorted(dois)
