# How Open Journal Browser works

Open Journal Browser helps researchers and library staff choose a journal, check whether an open access agreement covers it, and see where the institution publishes, who it works with, and what it cites. Every page combines the university's Pure repository with public registries of journals, publications, and agreements.

## What the browser shows

The browser has five main parts:

- The journal catalogue and finder. You can search journals by title, ISSN, topic, or abstract, and filter them by open access model, deal coverage, publication fee, subject, and the self-archiving rules that apply. The journal page shows Scimago metrics (SJR, best quartile, h-index, and OpenAlex citations) as context only; they never filter or rank results.
- Publications and authors. For the institution, each organisational unit, and each researcher, the browser shows publication counts, open access trends, and topics, plus the works that OpenAlex lists but Pure does not.
- Publishing agreements. Each deal page lists the publishers and journals it covers, who can use it, and any yearly cap on the number of articles.
- Collaboration partners. A map and a list show the organisations that co-author with the institution, and you can filter the shared works by partner type, country, funder, or project.
- Cited literature. For the works the institution's researchers cite, the browser shows the publishers and journals, their open access status, and whether a current deal covers them.

## Sources

| Source | What the browser takes from it |
|---|---|
| Pure | The institution's publications, researchers, and organisational units |
| OpenAlex | Journals, ISSN mappings, publication metadata, citations, list prices, publisher ownership, and reference lists |
| OpenAIRE Graph | A second check on publications, project and funder credits, and collaboration links that OpenAlex lacks |
| Crossref | Journal matches for DOIs that OpenAlex does not know, retraction notices, and the archives publishers name |
| openaccess.nl | Descriptions, periods, conditions, caps, and contracts of the Dutch publishing agreements |
| cOAlition S Journal Checker Tool and OA Forward | Journal lists of agreements, and agreements that an institution signed on its own |
| DOAJ | The directory of open access journals, their fee declarations, and the journals DOAJ removed |
| OpenAPC | Article processing charges that universities report having paid |
| Scimago Journal Rank | SJR scores, subject quartiles, and h-index values |
| Portico | The journals Portico preserves |
| JUFO and HK-dir | The Finnish and Norwegian journal levels |
| Jisc Open Policy Finder | Publishers' self-archiving rules, and the policies of funders |
| re3data | Certificates, identifier systems, and data licences of repositories |
| Publisher websites | The AI-training and text-mining permissions that publishers state on their sites |
| ROR and OpenFreeMap | Organisation names, types, locations, and parents, and the map tiles |

## When sources disagree

Sources sometimes give different values for the same journal, such as another website or another fee. The browser keeps one value and shows it on the journal page. When sources give different websites, the browser checks which of them load and prefers one that does.

## Guides in this section

- [How data is processed](how-data-is-processed.md) covers how the browser builds the lists of works, authors, and journals, what it leaves out, and how search ranks results.
- [Open access publishing deals](deals.md) covers how agreements are collected, matched to journals, and corrected by hand.
- [Open access status, fees, and policies](open-access-and-policies.md) covers open access models, fees, Scimago metrics, self-archiving rules, preservation, integrity signals, and AI policies.
- [Collaboration partners](collaborations.md) covers how partner organisations, map clusters, and funders are counted.
- [Cited literature](cited-works.md) covers how reference lists are matched, grouped by publisher, and checked against deals.
