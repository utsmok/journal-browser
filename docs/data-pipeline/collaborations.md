# Collaboration partners

The Partners page lists the organisations a university has published with, shows where they are on a map, links shared funders and projects, and lists the shared works. The sections below explain how partners are matched, how counts work, and where the data stops.

## What counts as a partner

A partner is an organisation with a ROR identifier named as an institution on one of the university's confirmed publications (see [How data is processed](how-data-is-processed.md) for how publications match on DOIs and persistent identifiers). Links are built in two passes:

1. **OpenAlex first**: Every institution on the work's OpenAlex authorships that carries a ROR identifier becomes a partner of the work. The university itself and organisations in its OpenAlex lineage are excluded so the university never appears as its own partner. Corresponding-author indicators come from the same authorships.
2. **OpenAIRE fallback**: Any work that receives no partner in the first pass takes its partners from its OpenAIRE Graph record, using linked organisations with a ROR identifier and excluding the university's own ROR identifiers.

An affiliation that resolves to no ROR identifier produces no partner. Name matching is not used, so the page shows fewer partners for works with incomplete affiliation metadata or partners without a ROR record.

## Where names, countries, and map positions come from

Partner profiles come from the Research Organization Registry (ROR, https://ror.org, data under CC0) and refresh nightly from the monthly ROR dump, so new records and renamed organisations arrive within weeks. Each record supplies the canonical name, organisation type, country, city, coordinates, parent organisation, aliases, profile links, and related organisations.

When ROR lists several types for an organisation, the browser picks one by a fixed order that puts what the organisation is over what it does. For example, a university hospital that also funds research counts as healthcare rather than a funder. A partner without a ROR record keeps the name from the work payload and has no type, country, or map position, appearing in a separate count below the map.

Map tiles come from OpenFreeMap (https://openfreemap.org), which serves OpenStreetMap data without an API key or cookies.

## How the numbers are built

Counts are calculated over the full active filter set on every request, so paging and sorting never change totals. Shared works use whole counting, meaning every listed partner receives full credit for the shared publication, alongside author-position counts.

| Number on the page | Definition |
|---|---|
| Shared works | Publications of the university in the selected years that name the partner |
| Corresponding author | Shared works where the partner lists a corresponding author |
| Author positions | Author positions affiliated with the partner, summed across the shared works |
| Share | Shared works divided by all works of the university in the selected years |
| Partners and works with a partner | Distinct partners and distinct works with at least one partner in the filter set |
| Circle size on the map | Scales with the logarithm of shared works so very large partners do not shrink smaller ones to dots |
| Circle colour on the map | The partner's organisation type from its ROR record |
| Number in a map cluster | Partners whose circles overlap at the current zoom, with a ring showing organisation-type proportions. Partners sharing coordinates stay grouped at every zoom and list their members when selected |
| Partners in view | Mapped partners inside the visible map area, updating as you pan and zoom |

A partner linked only through OpenAIRE carries a note in the list because its works have no OpenAlex institution to confirm the link.

## Funders and projects

Two sources supply funding credits on shared works:

- **OpenAlex grants**: Funders and award identifiers listed on a work in OpenAlex. OpenAlex records a grant only when it knows the funder or award identifier, so a funded work can still show no funder.
- **OpenAIRE projects**: Projects from the OpenAIRE Graph linked to a work, including project code, acronym, and funder name.

Because OpenAIRE names project funders in free text without an identifier while OpenAlex assigns funder identifiers, the pipeline resolves OpenAIRE funder names to OpenAlex funders using two rules. First, it matches exact display names ignoring case. Second, when no name matches, it checks grant numbers credited by both sources on the same work and links the OpenAlex funder that shares the most grant numbers when it accounts for at least three shared works and at least half of that name's shared works.

A resolved funder appears as one combined entry showing the OpenAlex name, both sources, and deduplicated work counts. Unresolved OpenAIRE names remain separate entries marked as OpenAIRE, and projects stay one entry per source. Funder and project filters narrow shared works to those carrying the selected credit.

Jisc funder policies match OpenAlex funders through funder identifiers. Jisc publishes FundRef ids, so each night the browser reads the ROR organisation dump, maps each FundRef id to the ROR id that lists it, and writes that ROR id onto the Jisc funder when none is stored. Matching prefers ROR, then falls back to FundRef as an alias. On the journal page a funder can therefore be selected by its Jisc Open Policy Finder id, its FundRef id (with or without the `10.13039/` prefix), or its ROR id.

## Years, collaboration size, and entity roll-up

The Partners page follows the global year selector in the top bar without a separate default cutoff.

- **Collaboration size**: Defaults to standard teams (20 or fewer partners per work) so mega-consortia with hundreds of co-authoring institutions do not inflate partner counts. You can switch to small teams (5 or fewer partners) or include mega-collaborations at any time.
- **Entity roll-up**: Enabled by default. Conservatively merges inactive or withdrawn ROR records into their single active successor and folds same-city hospital locations or embedded university facilities (such as shared medical centres or embedded institutes) into their parent organisation, while keeping distinct universities and multi-institute research societies separate. Toggle this off to inspect raw ROR records.
- **Search**: Matches partner display names, ROR acronyms and aliases, cities, and ROR identifiers.
- **Project deduplication**: Filters out placeholder codes (such as `unidentified`) and merges OpenAlex awards with OpenAIRE projects that share a resolved funder and grant code.

## Known limits

- Works whose affiliations carry no ROR identifier produce no collaboration partner.
- OpenAIRE supplies partners only for works that have no OpenAlex institution link.
- A partner without a ROR record has no organisation type, country, or map position.
- OpenAlex records a grant only when it knows either the funder or the award identifier.
- Project codes and acronyms appear as provided by OpenAIRE.
