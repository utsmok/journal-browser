# Collaboration partners

The **Partners** page lists the organisations the university has published with, shows them on a map, and lists the shared works and the funders and projects behind them. This guide explains how partners are found, how the numbers are counted, and what the data misses.

## What counts as a partner

A partner is an organisation with a ROR ID that appears as an affiliation on one of the university's confirmed publications. [How data is processed](how-data-is-processed.md) explains how publications are confirmed. The browser finds partners in two steps:

1. It takes every institution with a ROR ID from the authors of the work in OpenAlex. The university and the organisations that OpenAlex places under it are left out, so the university is never its own partner. The same OpenAlex authorships say which partner has the corresponding author.
2. A work that gets no partner in step 1 takes its partners from its OpenAIRE Graph record: the linked organisations with a ROR ID, without the university's own ROR IDs.

An affiliation without a ROR ID gives no partner. The browser doesn't match organisations by name, so works with incomplete affiliations, and partners without a ROR record, show fewer partners than they have.

## Names, countries, and map positions

Partner details come from the [Research Organization Registry (ROR)](https://ror.org), whose data is in the public domain (CC0). ROR publishes a new data file every month, and the browser reads the latest one every night, so new and renamed organisations appear within weeks. Each record gives the name, type, country, city, coordinates, parent organisation, other names, links, and related organisations.

When ROR lists several types for an organisation, the browser picks one in a fixed order that puts what the organisation is before what it does. A university hospital that also funds research therefore counts as healthcare, not as a funder. A partner without a ROR record keeps the name from the work's metadata. It has no type, country, or map position, and the page counts such partners separately below the map.

The map tiles come from [OpenFreeMap](https://openfreemap.org), which serves OpenStreetMap data without an API key or cookies.

## How the numbers are counted

Each number covers everything that matches your filters, so paging and sorting never change a total. Each shared work counts in full for every partner on it, which is called whole counting. The page also counts the author positions of each partner.

| Number on the page | Meaning |
|---|---|
| Shared works | The university's publications in the selected years that name the partner |
| Corresponding author | Shared works whose corresponding author is at the partner |
| Author positions | The authors on the shared works who are affiliated with the partner, added up |
| Share | Shared works divided by all works of the university in the selected years |
| Partners and works with a partner | The number of different partners, and of works with at least one partner, that match the filters |
| Circle size on the map | Grows with the logarithm of shared works, so that the largest partners don't shrink the others to dots |
| Circle color on the map | The partner's organisation type in ROR |
| Number in a map cluster | The partners whose circles overlap at the current zoom level. The ring around it shows the mix of organisation types. Partners at the same coordinates stay together at every zoom level and list their members when you select the cluster |
| Partners in view | The partners inside the visible part of the map, updated as you move and zoom |

A partner that only OpenAIRE links to a work has a note in the list, because OpenAlex doesn't confirm the link.

## Funders and projects

Two sources name the funding of shared works:

- OpenAlex lists funders and grant numbers on a work. It only records a grant when it knows the funder or the grant number, so a funded work can show no funder.
- The OpenAIRE Graph links projects to works, with the project code, acronym, and funder name.

OpenAIRE names a project's funder as text, and OpenAlex gives each funder an ID. The browser links an OpenAIRE funder name to an OpenAlex funder in one of two ways:

1. The names are the same, ignoring capitals.
2. If no name matches, the browser compares the grant numbers that both sources list on the same works. It links the OpenAlex funder that shares the most grant numbers, when those cover at least three shared works and at least half of the shared works with that OpenAIRE name.

A linked funder appears once, under its OpenAlex name, with both sources and with each work counted once. An OpenAIRE name that can't be linked stays a separate entry marked OpenAIRE. Projects keep one entry per source. The funder and project filters narrow the shared works to those with the selected funder or project.

Funder policies from Jisc Open Policy Finder are matched to OpenAlex funders by funder ID. Jisc uses FundRef IDs. Every night the browser reads the ROR data file, finds the ROR ID that lists each FundRef ID, and adds it to the Jisc funder when the funder has no ROR ID yet. Matching uses the ROR ID first and the FundRef ID second. On the journal page you can therefore choose a funder by its Jisc Open Policy Finder ID, its FundRef ID (with or without the `10.13039/` prefix), or its ROR ID.

## Years, team size, and merged organisations

The **Partners** page uses the years you select in the top bar.

- Team size. By default the page counts works with 20 partners or fewer, so that consortia with hundreds of member institutions don't inflate the counts. You can switch to small teams of 5 partners or fewer, or include the large consortia.
- Merged organisations. This option is on by default. It merges a ROR record that is inactive or withdrawn into its single active successor. It also merges hospital sites in the same city, and facilities inside a university such as a shared medical centre or an institute, into their parent organisation. Separate universities and research societies with many institutes stay separate. Turn the option off to see each ROR record on its own.
- Search. The search box matches partner names, ROR acronyms and other names, cities, and ROR IDs.
- Projects. The page drops placeholder codes such as `unidentified`, and merges an OpenAlex grant with an OpenAIRE project when both have the same funder and grant code.

## Known limits

- A work whose affiliations have no ROR ID gives no partner.
- OpenAIRE supplies partners only for works without an institution in OpenAlex.
- A partner without a ROR record has no organisation type, country, or map position.
- OpenAlex records a grant only when it knows the funder or the grant number.
- Project codes and acronyms appear as OpenAIRE provides them.
