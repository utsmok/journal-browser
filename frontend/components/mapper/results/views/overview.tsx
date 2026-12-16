"use client";

/**
 * Overview view (Lens analysis): counts of the visible results by
 * publication year, venue, author, topic, search method and topic
 * group. Choosing a bar sets the matching filter; bars split into
 * seeds, kept papers and the rest.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import {
  clusterColor,
  NO_CLUSTER_COLOR,
  overviewBars,
  STATE_COLORS,
  type Bar,
} from "@/lib/mapper/results-graph";
import { useResultsView, type SearchMethod } from "@/lib/mapper/results";

const LIMIT = 15;

type SectionProps = {
  title: string;
  bars: Bar[];
  more: number;
  onPick: (value: string | number) => void;
  /** Optional colour swatch in front of the label (topic groups). */
  swatch?: (bar: Bar) => string;
};

function Section({ title, bars, more, onPick, swatch }: SectionProps) {
  const t = useTranslations("mapperViews");
  const max = Math.max(1, ...bars.map((bar) => bar.count));
  return (
    <section className="space-y-1">
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="space-y-0.5">
        {bars.map((bar) => (
          <li key={String(bar.value)}>
            <button
              type="button"
              onClick={() => onPick(bar.value)}
              className="flex w-full items-center gap-2 rounded-[var(--radius)] px-1 py-0.5 text-left text-xs hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            >
              <span className="flex w-40 shrink-0 items-center gap-1.5">
                {swatch && (
                  <span
                    aria-hidden
                    className="inline-block size-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: swatch(bar) }}
                  />
                )}
                <span className="truncate" title={bar.label}>
                  {bar.label}
                </span>
              </span>
              <span
                className="flex h-2.5 flex-1 overflow-hidden rounded-sm bg-[var(--muted)]"
                aria-hidden
              >
                <span
                  style={{
                    width: `${(bar.seeds / max) * 100}%`,
                    backgroundColor: STATE_COLORS.core,
                  }}
                />
                <span
                  style={{
                    width: `${(bar.kept / max) * 100}%`,
                    backgroundColor: STATE_COLORS.included,
                  }}
                />
                <span
                  style={{
                    width: `${((bar.count - bar.seeds - bar.kept) / max) * 100}%`,
                    backgroundColor: NO_CLUSTER_COLOR,
                  }}
                />
              </span>
              <span className="w-8 text-right tabular-nums text-[var(--muted-foreground)]">
                {bar.count}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {more > 0 && (
        <p className="text-xs text-[var(--muted-foreground)]">
          {t("overview.more", { count: more })}
        </p>
      )}
    </section>
  );
}

/** Distinct non-blank values behind a section, for the "more" line. */
function distinct(values: (string | number | null | undefined)[]): number {
  return new Set(values.filter((value) => value !== null && value !== undefined && value !== ""))
    .size;
}

export default function OverviewView() {
  const { visible, data, setFilters } = useResultsView();
  const t = useTranslations("mapperViews");

  const years = overviewBars(visible, (row) => [row.year], LIMIT).sort(
    (a, b) => Number(b.value) - Number(a.value),
  );
  const venues = overviewBars(visible, (row) => [row.venue], LIMIT);
  const authors = overviewBars(visible, (row) => row.authors, LIMIT);
  const topics = overviewBars(visible, (row) => [row.topic], LIMIT);
  const methods = overviewBars(visible, (row) => row.methods, LIMIT).map((bar) => ({
    ...bar,
    label: t(`overview.methodLabels.${bar.value}`),
  }));
  const clusters = [...(data?.clusters ?? [])].sort((a, b) => b.size - a.size).slice(0, LIMIT);
  const clusterBars: Bar[] = clusters.map((cluster) => ({
    value: cluster.id,
    label: cluster.label,
    count: cluster.size,
    seeds: cluster.seeds,
    kept: cluster.kept,
  }));

  if (visible.length === 0 && clusters.length === 0) {
    return <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">{t("empty")}</p>;
  }

  return (
    <div className="space-y-2">
      <div className="grid items-start gap-x-8 gap-y-4 md:grid-cols-2">
        <Section
          title={t("overview.years")}
          bars={years}
          more={distinct(visible.map((row) => row.year)) - years.length}
          onPick={(year) => setFilters({ yearFrom: Number(year), yearTo: Number(year) })}
        />
        <Section
          title={t("overview.methods")}
          bars={methods}
          more={0}
          onPick={(method) => setFilters({ methods: [method as SearchMethod] })}
        />
        <Section
          title={t("overview.venues")}
          bars={venues}
          more={distinct(visible.map((row) => row.venue)) - venues.length}
          onPick={(venue) => setFilters({ venues: [String(venue)] })}
        />
        <Section
          title={t("overview.topics")}
          bars={topics}
          more={distinct(visible.map((row) => row.topic)) - topics.length}
          onPick={(topic) => setFilters({ text: String(topic) })}
        />
        <Section
          title={t("overview.authors")}
          bars={authors}
          more={distinct(visible.flatMap((row) => row.authors)) - authors.length}
          onPick={(author) => setFilters({ text: String(author) })}
        />
        <Section
          title={t("overview.clusters")}
          bars={clusterBars}
          more={Math.max(0, (data?.clusters.length ?? 0) - clusterBars.length)}
          onPick={(id) => setFilters({ clusters: [Number(id)] })}
          swatch={(bar) => clusterColor(Number(bar.value))}
        />
      </div>
    </div>
  );
}
