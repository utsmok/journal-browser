"use client";

import * as React from "react";

import type { MapData, PanelState, Paper } from "@/components/mapper/map/types";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatInt } from "@/lib/format";

const linkCls = "text-[var(--primary-text)] underline-offset-2 hover:underline";

/** The home-institution view: department people behind the map's home
 * papers, plus the collaborating institutions, funders and journals that
 * co-occur with them. Only populated when the project has an institution. */
export function InstitutionSection({
  data,
  papersById,
  onOpen,
}: {
  data: MapData;
  papersById: Map<string, Paper>;
  onOpen: (state: PanelState) => void;
}) {
  const inst = data.institution;
  const homePapers = React.useMemo(
    () => data.papers.filter((p) => p.inst).sort((a, b) => b.cites - a.cites),
    [data.papers],
  );

  if (!inst.name) {
    return (
      <p className="max-w-prose text-sm text-[var(--muted-foreground)]">
        No institution is set for this project, so there is no home view. Choose one under Project
        settings in the stage rail, rerun the map harvest with institution groups, and rebuild the
        map.
      </p>
    );
  }

  const openIds = (title: string, note: string, ids: string[]) => {
    onOpen({
      mode: "papers",
      title,
      note,
      filterHint: { onlyInst: true, label: title },
      papers: ids.flatMap((id) => {
        const p = papersById.get(id);
        return p ? [p] : [];
      }),
    });
  };

  return (
    <div className="space-y-8">
      <div>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-semibold">{inst.name} in this map</h3>
          <button
            type="button"
            onClick={() =>
              openIds(
                `${inst.name} papers`,
                "Papers with a home-institution DOI match.",
                homePapers.map((p) => p.id),
              )
            }
            className={`cursor-pointer text-xs ${linkCls}`}
          >
            Show all {formatInt(homePapers.length)} home papers
          </button>
        </div>
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
          People and groups come from department records joined by DOI; external co-authors are
          never counted.
        </p>
        <div className="mt-3 overflow-x-auto rounded-[var(--radius)] border border-[var(--border)]">
          <Table className="min-w-[640px]">
            <TableHeader>
              <TableRow>
                <TableHead>Person</TableHead>
                <TableHead>Groups</TableHead>
                <TableHead className="text-right">Papers in this map</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {inst.people.map((person) => (
                <TableRow key={person.id}>
                  <TableCell className="align-top font-medium">{person.name}</TableCell>
                  <TableCell className="align-top text-xs text-[var(--muted-foreground)]">
                    {person.groups.join(", ")}
                  </TableCell>
                  <TableCell className="align-top text-right tabular-nums">
                    <button
                      type="button"
                      onClick={() =>
                        openIds(
                          person.name,
                          "Home papers in this map authored by this person.",
                          person.papers,
                        )
                      }
                      className={`cursor-pointer font-medium ${linkCls}`}
                    >
                      {formatInt(person.papers.length)}
                    </button>
                  </TableCell>
                </TableRow>
              ))}
              {inst.people.length === 0 && (
                <TableRow>
                  <TableCell colSpan={3} className="text-xs text-[var(--muted-foreground)]">
                    No department authors matched the home papers of this map.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      </div>

      <div className="grid gap-6 min-[1024px]:grid-cols-3">
        <ListBlock
          title="Collaborating institutions"
          intro="Top co-authorship partners on home papers in this map."
          items={inst.partners.slice(0, 10).map((p) => ({
            key: p.ror,
            label: p.name,
            meta: p.country || p.orgType,
            count: p.count,
            papers: p.papers,
          }))}
          openIds={openIds}
          emptyLabel="No partners recorded for the home papers."
        />
        <ListBlock
          title="Funders"
          intro="Funders acknowledged on the home papers in this map."
          items={inst.funders.slice(0, 12).map((f) => ({
            key: f.openalexId ?? f.name,
            label: f.name,
            meta: "",
            count: f.count,
            papers: f.papers,
          }))}
          openIds={openIds}
          emptyLabel="No funders recorded for the home papers."
        />
        <ListBlock
          title="Key venues"
          intro="Journals publishing the most home papers in this map."
          items={inst.journals.slice(0, 12).map((j) => ({
            key: j.issnL,
            label: j.title,
            meta: j.quartile ?? "",
            count: j.count,
            papers: j.papers,
          }))}
          openIds={openIds}
          emptyLabel="No journals matched the home papers."
        />
      </div>
    </div>
  );
}

type ListItem = {
  key: string;
  label: string;
  meta: string;
  count: number;
  papers: string[];
};

function ListBlock({
  title,
  intro,
  items,
  openIds,
  emptyLabel,
}: {
  title: string;
  intro: string;
  items: ListItem[];
  openIds: (title: string, note: string, ids: string[]) => void;
  emptyLabel: string;
}) {
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="mt-1 text-xs text-[var(--muted-foreground)]">{intro}</p>
      <ul className="mt-2 space-y-1.5 text-xs">
        {items.map((item) => (
          <li key={item.key} className="flex items-baseline justify-between gap-2">
            <span className="flex min-w-0 items-center gap-1.5">
              <span className="truncate font-medium">{item.label}</span>
              {item.meta && (
                <Badge variant="outline" className="px-1 py-0 text-[10px]">
                  {item.meta}
                </Badge>
              )}
            </span>
            <button
              type="button"
              onClick={() => openIds(item.label, `${title} behind the home papers.`, item.papers)}
              className={`shrink-0 cursor-pointer tabular-nums ${linkCls}`}
            >
              {formatInt(item.count)}
            </button>
          </li>
        ))}
        {items.length === 0 && <li className="text-[var(--muted-foreground)]">{emptyLabel}</li>}
      </ul>
    </div>
  );
}
