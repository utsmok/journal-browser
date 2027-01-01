"use client";

import { flexRender, tableFeatures, useTable, type ColumnDef } from "@tanstack/react-table";
import { Compass, HelpCircle, Loader2, Search, SlidersHorizontal } from "lucide-react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { notFound, usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { ActiveFiltersBar, type ActiveFilterChip } from "@/components/active-filters-bar";
import { DealBadge, FunderFitBadge, OaTypeBadge } from "@/components/badges";
import { FilterLayout } from "@/components/filter-layout";
import { FilterPanel, QualityToggles } from "@/components/filter-panel";
import { GuideWizard } from "@/components/guide/guide-wizard";
import { rememberDirectoryUrl } from "@/components/journal/section-nav";
import { LoadingBar } from "@/components/loading-bar";
import { startNavigationProgress } from "@/components/navigation-progress";
import { OnboardingBanner, useOnboardingState } from "@/components/onboarding-banner";
import { PageTabs } from "@/components/page-tabs";
import { FunderPicker } from "@/components/funder/funder-picker";
import { Pagination } from "@/components/search/pagination";
import { journalsLandingParams } from "@/components/search/params";
import { SortHead } from "@/components/search/sort-head";
import { ShortlistToggle } from "@/components/shortlist/shortlist-toggle";
import { SourceNote } from "@/components/source-note";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Hint, InfoTip } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import { TabPanel, Tabs } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useDeals, useFacets, useInstitutionsDirectory, useJournals } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSearchShortcut } from "@/hooks/use-search-shortcut";
import { useSiteMeta } from "@/hooks/use-site-meta";
import { useYearRange } from "@/hooks/use-year-filter";
import { encodeNamePath, errorMessage, type JournalListItem, type SortKey } from "@/lib/api";
import { displayPublisherName } from "@/lib/deal-links";
import { apcSummary, formatInt } from "@/lib/format";
import { ApcText } from "@/components/apc-text";
import { useFunderPrefs } from "@/lib/funder-prefs";
import { COLUMN_SORTS, PUB_TYPE_LABELS, SEARCH_IN_OPTIONS, SORTS } from "@/lib/search-config";
import { patchSearchParams, replaceSearchParams } from "@/lib/url-params";

const SEARCH_INPUT_ID = "journal-search";

// The search table sorts server-side and hides no columns: core features
// only. tableMeta types the meta the headers read for the sort state.
const CORE_FEATURES = tableFeatures({
  tableMeta: {} as {
    sort: SortKey;
    dir: "asc" | "desc" | null;
    cycleSort: (columnId: string) => void;
    disabled: boolean;
  },
});

export function JournalsLanding({ initialView = "browse" }: { initialView?: "browse" | "guide" }) {
  const t = useTranslations("home");
  const ts = useTranslations("search");
  const tc = useTranslations("common");
  const tg = useTranslations("guide");
  const inst = useInstitution();

  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const site = useSiteMeta();
  const institutions = useInstitutionsDirectory();
  const instShort = site.short || site.name;

  const pubTypeLabel = React.useCallback(
    (code: string) => {
      const labelKey = PUB_TYPE_LABELS[code];
      return labelKey ? ts(labelKey) : code;
    },
    [ts],
  );

  const [funder, setFunder] = useFunderPrefs();
  const onboarding = useOnboardingState();
  const { year_from, year_to } = useYearRange();

  const {
    view,
    q: spQ,
    sort,
    dir,
    deal,
    dealId,
    oa,
    doaj,
    topics,
    publishers,
    hasApc,
    hasWorks,
    greenOas,
    active,
    vouched,
    searchIn,
    oaTypes,
    pubTypes,
    languages,
    licenses,
    scopeTags,
    preserved,
    semanticMode,
    semantic,
    funderFits,
    cursor,
    query,
  } = journalsLandingParams(sp, initialView, { funder, yearFrom: year_from, yearTo: year_to });

  const [input, setInput] = React.useState(spQ);
  const lastCommittedQ = React.useRef(spQ);
  const [stack, setStack] = React.useState<string[]>([]);

  useSearchShortcut(SEARCH_INPUT_ID);

  const filtersKey = React.useMemo(() => {
    const withoutCursor = new URLSearchParams(sp.toString());
    withoutCursor.delete("cursor");
    withoutCursor.delete("p");
    return withoutCursor.toString();
  }, [sp]);
  const firstRun = React.useRef(true);
  React.useEffect(() => {
    if (firstRun.current) {
      firstRun.current = false;
      try {
        const saved = JSON.parse(sessionStorage.getItem("jb-cursor-stack") ?? "[]");
        if (Array.isArray(saved) && saved.length) {
          setStack(saved);
          return;
        }
      } catch {
        // corrupted storage: fall through to a fresh stack
      }
      if (cursor) setStack([cursor]);
      return;
    }
    setStack([]);
    try {
      sessionStorage.removeItem("jb-cursor-stack");
    } catch {
      // ignore storage errors in restricted browsing contexts
    }
  }, [filtersKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const update = React.useCallback(
    (patch: Record<string, string | undefined>) => {
      setStack([]);
      try {
        sessionStorage.removeItem("jb-cursor-stack");
      } catch {
        // ignore storage errors in restricted browsing contexts
      }
      patchSearchParams(pathname, patch, { drop: ["cursor", "p"] });
    },
    [pathname],
  );

  const moveTo = (nextStack: string[], nextCursor: string | undefined) => {
    setStack(nextStack);
    try {
      sessionStorage.setItem("jb-cursor-stack", JSON.stringify(nextStack));
    } catch {
      // ignore storage errors in restricted browsing contexts
    }
    const next = new URLSearchParams(
      typeof window !== "undefined" ? window.location.search : sp.toString(),
    );
    if (nextCursor) next.set("cursor", nextCursor);
    else next.delete("cursor");
    next.set("p", String(nextStack.length + 1));
    replaceSearchParams(pathname, next);
  };

  const yearsKey = `${year_from ?? ""}-${year_to ?? ""}`;
  const prevYearsKey = React.useRef(yearsKey);
  React.useEffect(() => {
    if (prevYearsKey.current === yearsKey) return;
    prevYearsKey.current = yearsKey;
    if (cursor !== undefined || sp.get("p") !== null) update({ cursor: undefined, p: undefined });
  }, [yearsKey]); // eslint-disable-line react-hooks/exhaustive-deps

  React.useEffect(() => {
    if (spQ !== lastCommittedQ.current) {
      lastCommittedQ.current = spQ;
      setInput(spQ);
    }
  }, [spQ]);
  React.useEffect(() => {
    if (view !== "browse") return;
    const timer = setTimeout(() => {
      if (input !== spQ) {
        lastCommittedQ.current = input;
        update({ q: input || undefined });
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [input, spQ, update, view]);

  const { data, isPending, isFetching, isError, error, refetch } = useJournals(query, semantic);
  const facetsQuery = useFacets(query, { enabled: view === "browse" && !semantic });
  const dealsQuery = useDeals("all", { enabled: dealId !== undefined });

  const facets = facetsQuery.isPending ? undefined : (facetsQuery.data?.facets ?? {});
  const facetsError = facetsQuery.isError;

  const filterSelection = {
    deal,
    oa,
    doaj,
    topics,
    publishers,
    hasApc,
    hasWorks,
    greenOas,
    funderFits,
    oaTypes,
    pubTypes,
    languages,
    licenses,
    scopeTags,
    preserved,
  };

  const toggleFilter = (key: string, value: string) =>
    update({ [key]: sp.get(key) === value ? undefined : value });

  // Both default on: the URL carries "false" only while a toggle is off.
  const toggleQuality = (key: "active" | "vouched") =>
    update({ [key]: (key === "active" ? active : vouched) ? "false" : undefined });

  const multiFilters: Record<string, { values: string[]; sep: string }> = {
    oa_type: { values: oaTypes, sep: "," },
    language: { values: languages, sep: "," },
    license: { values: licenses, sep: "|" },
    scope_tag: { values: scopeTags, sep: "|" },
    topic: { values: topics, sep: "|" },
    publisher: { values: publishers, sep: "|" },
    pub_type: { values: pubTypes, sep: "|" },
    green_oa: { values: greenOas, sep: "|" },
    funder_fit: { values: funderFits, sep: "|" },
  };
  const toggleMulti = (key: string, value: string) => {
    const entry = multiFilters[key];
    if (!entry) return toggleFilter(key, value);
    const next = entry.values.includes(value)
      ? entry.values.filter((v) => v !== value)
      : [...entry.values, value];
    update({ [key]: next.join(entry.sep) || undefined });
  };
  const handleFacetToggle = (key: string, value: string) =>
    key in multiFilters ? toggleMulti(key, value) : toggleFilter(key, value);

  const cycleSort = (columnId: string) => {
    const spec = COLUMN_SORTS[columnId];
    if (!spec) return;
    if (sort !== spec.key) {
      update({ sort: spec.key, dir: spec.natural });
      return;
    }
    const atNatural = (dir ?? spec.natural) === spec.natural;
    update(
      atNatural
        ? { sort: spec.key, dir: spec.natural === "asc" ? "desc" : "asc" }
        : { sort: undefined, dir: undefined },
    );
  };

  const columns: ColumnDef<typeof CORE_FEATURES, JournalListItem>[] = [
    {
      accessorKey: "title",
      meta: { columnId: "title" },
      header: ({ table }) => (
        <SortHead columnId="title" label={t("table.journal")} state={table.options.meta!} />
      ),
      cell: (info) => (
        <div className="flex max-w-md items-start gap-2">
          <ShortlistToggle
            inst={inst}
            issnL={info.row.original.issn_l}
            title={info.row.original.title ?? info.row.original.issn_l}
            className="-my-0.5"
          />
          <div className="min-w-0">
            <Link
              href={`/${inst}/journals/${info.row.original.issn_l}`}
              onClick={(event) => event.stopPropagation()}
              className="font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
            >
              {info.row.original.title ?? info.row.original.issn_l}
            </Link>
            {info.row.original.pub_type && info.row.original.pub_type !== "journal" && (
              <span className="ml-2 text-xs text-[var(--muted-foreground)]">
                <Hint content={t("table.pubTypeTooltip", { type: info.row.original.pub_type })}>
                  {pubTypeLabel(info.row.original.pub_type)}
                </Hint>
              </span>
            )}
            {info.row.original.is_in_doaj && (
              <span className="ml-2 cursor-help align-middle text-[10px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                <Hint content={t("table.doajTooltip")}>DOAJ</Hint>
              </span>
            )}
            {info.row.original.license && (
              <span className="ml-2 cursor-help align-middle text-[10px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                <Hint content={t("table.licenseTooltip")}>{info.row.original.license}</Hint>
              </span>
            )}
            {info.row.original.why && (
              <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                {info.row.original.why}
              </p>
            )}
          </div>
        </div>
      ),
    },
    {
      id: "publisher",
      meta: { columnId: "publisher" },
      header: ({ table }) => (
        <SortHead columnId="publisher" label={t("table.publisher")} state={table.options.meta!} />
      ),
      cell: (info) => {
        const row = info.row.original;
        const v = row.publisher_canonical ?? row.publisher_name;
        if (!v) return <span>—</span>;
        return (
          <Link
            href={`/${inst}/publisher/${encodeNamePath(v)}`}
            onClick={(event) => event.stopPropagation()}
            className="block max-w-40 truncate underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
            title={v}
          >
            {v}
          </Link>
        );
      },
    },
    {
      accessorKey: "deal_covered",
      header: () => <span className="sr-only">{t("table.dealCoverage")}</span>,
      cell: (info) => {
        const row = info.row.original;
        return <DealBadge covered={row.deal_covered} capped={row.deal_cap_reached} />;
      },
    },
    {
      accessorKey: "funder_fit",
      header: () => <span className="sr-only">{t("table.funderFit")}</span>,
      cell: (info) => {
        const fit = info.row.original.funder_fit;
        return <FunderFitBadge status={fit?.status ?? null} reasons={fit?.reasons ?? []} />;
      },
    },
    {
      accessorKey: "is_oa",
      header: () => <span className="sr-only">{t("table.oaType")}</span>,
      cell: (info) => {
        const row = info.row.original;
        return <OaTypeBadge oaType={row.oa_type} isOa={row.is_oa} />;
      },
    },
    {
      accessorKey: "works",
      meta: { columnId: "works" },
      header: ({ table }) => (
        <SortHead
          columnId="works"
          label={t("table.works")}
          hint={t("table.worksTitle", {
            inst: instShort,
            windowStart: site.windowStart === undefined ? "none" : String(site.windowStart),
            yearRange: year_from === undefined ? "none" : `${year_from} to ${year_to}`,
          })}
          state={table.options.meta!}
        />
      ),
      cell: (info) => <span className="tabular-nums">{formatInt(info.getValue<number>())}</span>,
    },
    {
      accessorKey: "apc_low",
      meta: { columnId: "apc" },
      header: ({ table }) => (
        <SortHead
          columnId="apc"
          label={t("table.apc")}
          hint={t("table.apcTooltip")}
          state={table.options.meta!}
        />
      ),
      cell: (info) => <ApcText apc={info.row.original} />,
    },
    {
      accessorKey: "primary_topic",
      meta: { columnId: "topic" },
      header: ({ table }) => (
        <SortHead
          columnId="topic"
          label={t("table.topic")}
          hint={t("table.topicTooltip")}
          state={table.options.meta!}
        />
      ),
      cell: (info) => {
        const v = info.getValue<string | null>();
        if (!v) return <span className="text-[var(--muted-foreground)]">—</span>;
        return (
          <Hint content={t("table.topicFilterTitle", { topic: v })}>
            <button
              type="button"
              className="block max-w-44 truncate text-left underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
              onClick={(event) => {
                event.stopPropagation();
                update({ topic: (topics.includes(v) ? topics : [...topics, v]).join("|") });
              }}
            >
              {v}
            </button>
          </Hint>
        );
      },
    },
  ];

  const rows = data?.items ?? [];
  const table = useTable({
    data: rows,
    columns,
    features: CORE_FEATURES,
    // Header renderers stay memoized and read the current sort from here.
    meta: { sort, dir, cycleSort, disabled: semanticMode },
  });

  const ariaSortFor = (meta: unknown): "ascending" | "descending" | undefined => {
    const columnId = (meta as { columnId?: string } | undefined)?.columnId;
    const spec = columnId ? COLUMN_SORTS[columnId] : undefined;
    if (!spec || semanticMode || sort !== spec.key) return undefined;
    return (dir ?? spec.natural) === "asc" ? "ascending" : "descending";
  };

  const pParam = parseInt(sp.get("p") ?? "", 10);
  const page = Number.isFinite(pParam) && pParam > 0 ? pParam : stack.length + 1;
  const pageStart = (page - 1) * (query.limit ?? 40) + 1;
  const hasNonQueryFilters = Boolean(
    deal ||
      dealId !== undefined ||
      oa !== null ||
      doaj !== null ||
      topics.length > 0 ||
      publishers.length > 0 ||
      hasApc !== null ||
      hasWorks !== null ||
      greenOas.length > 0 ||
      funder ||
      funderFits.length > 0 ||
      oaTypes.length > 0 ||
      pubTypes.length > 0 ||
      languages.length > 0 ||
      licenses.length > 0 ||
      scopeTags.length > 0 ||
      preserved !== null ||
      !active ||
      !vouched,
  );
  const hasFilters = Boolean(spQ) || hasNonQueryFilters;

  const clearFilters = () => {
    lastCommittedQ.current = "";
    setInput("");
    if (funder) setFunder(null);
    update({
      q: undefined,
      search_in: undefined,
      deal: undefined,
      deal_id: undefined,
      oa: undefined,
      doaj: undefined,
      topic: undefined,
      publisher: undefined,
      has_apc: undefined,
      has_works: undefined,
      green_oa: undefined,
      funder_fit: undefined,
      scope_tag: undefined,
      oa_type: undefined,
      pub_type: undefined,
      language: undefined,
      license: undefined,
      preserved: undefined,
      active: undefined,
      vouched: undefined,
    });
  };

  React.useEffect(() => {
    if (view !== "browse") return;
    if (hasFilters) rememberDirectoryUrl("jb-last-search", `${pathname}?${sp.toString()}`);
  }, [hasFilters, pathname, sp, view]);

  if (institutions.isSuccess && !institutions.data?.some((i) => i.code === inst)) notFound();

  const matchedDeal =
    dealId !== undefined ? dealsQuery.data?.find((d) => d.id === dealId) : undefined;
  const dealChipLabel = matchedDeal
    ? displayPublisherName(matchedDeal.publisher_name) || `#${dealId}`
    : `#${dealId}`;

  const filterChips: ActiveFilterChip[] = [
    ...(spQ
      ? [
          {
            id: "q",
            label: t("toolbar.chipSearch", { value: spQ }),
            onRemove: () => {
              lastCommittedQ.current = "";
              setInput("");
              update({ q: undefined });
            },
          },
        ]
      : []),
    ...(searchIn !== "all" && spQ
      ? [
          {
            id: "search_in",
            label: t("toolbar.chipScope", {
              value: (() => {
                const opt = SEARCH_IN_OPTIONS.find((o) => o.value === searchIn);
                return opt ? ts(opt.labelKey) : searchIn;
              })(),
            }),
            onRemove: () => update({ search_in: undefined }),
          },
        ]
      : []),
    ...(dealId !== undefined
      ? [
          {
            id: "deal_id",
            label: t("toolbar.chipDealId", { name: dealChipLabel }),
            onRemove: () => update({ deal_id: undefined }),
          },
        ]
      : []),
    ...(deal
      ? [
          {
            id: "deal",
            label: `${tc("facets.groupDeal")}: ${
              deal === "covered" ? tc("facets.dealCovered") : tc("facets.dealNone")
            }`,
            onRemove: () => update({ deal: undefined }),
          },
        ]
      : []),
    ...(oa !== null
      ? [
          {
            id: "oa",
            label: `${tc("facets.groupOpenAccess")}: ${
              oa === "true" ? tc("facets.oaYes") : tc("facets.oaNo")
            }`,
            onRemove: () => update({ oa: undefined }),
          },
        ]
      : []),
    ...oaTypes.map((v) => ({
      id: `oa_type:${v}`,
      label: `${tc("facets.groupOaType")}: ${v}`,
      onRemove: () => toggleMulti("oa_type", v),
    })),
    ...(doaj !== null
      ? [
          {
            id: "doaj",
            label: `${tc("facets.groupDoaj")}: ${
              doaj === "true" ? tc("facets.doajYes") : tc("facets.doajNo")
            }`,
            onRemove: () => update({ doaj: undefined }),
          },
        ]
      : []),
    ...pubTypes.map((v) => ({
      id: `pub_type:${v}`,
      label: `${tc("facets.groupVenueType")}: ${pubTypeLabel(v)}`,
      onRemove: () => toggleMulti("pub_type", v),
    })),
    ...languages.map((v) => ({
      id: `language:${v}`,
      label: `${tc("facets.groupLanguage")}: ${
        ts.has(`languages.${v}`) ? ts(`languages.${v}`) : v
      }`,
      onRemove: () => toggleMulti("language", v),
    })),
    ...licenses.map((v) => ({
      id: `license:${v}`,
      label: `${tc("facets.groupLicense")}: ${v}`,
      onRemove: () => toggleMulti("license", v),
    })),
    ...scopeTags.map((v) => ({
      id: `scope_tag:${v}`,
      label: `${tc("facets.groupScopeTags")}: ${v}`,
      onRemove: () => toggleMulti("scope_tag", v),
    })),
    ...(preserved !== null
      ? [
          {
            id: "preserved",
            label: `${tc("facets.groupPreserved")}: ${
              preserved === "true" ? tc("facets.preservedYes") : tc("facets.preservedNo")
            }`,
            onRemove: () => update({ preserved: undefined }),
          },
        ]
      : []),
    ...(hasApc !== null
      ? [
          {
            id: "has_apc",
            label: `${tc("facets.groupApc")}: ${
              hasApc === "true" ? tc("facets.apcKnown") : tc("facets.apcUnknown")
            }`,
            onRemove: () => update({ has_apc: undefined }),
          },
        ]
      : []),
    ...(hasWorks !== null
      ? [
          {
            id: "has_works",
            label: `${tc("facets.groupInstWorks", { short: site.short })}: ${
              hasWorks === "true"
                ? tc("facets.instWorksYes", { short: site.short })
                : tc("facets.instWorksNo", { short: site.short })
            }`,
            onRemove: () => update({ has_works: undefined }),
          },
        ]
      : []),
    ...greenOas.map((v) => ({
      id: `green_oa:${v}`,
      label: `${tc("facets.groupGreenOa")}: ${v}`,
      onRemove: () => toggleMulti("green_oa", v),
    })),
    ...(funder
      ? [
          {
            id: "funder",
            label: tc("funder.selectedLabel", { name: funder.name }),
            onRemove: () => {
              setFunder(null);
              update({ funder_fit: undefined });
            },
          },
        ]
      : []),
    ...funderFits.map((v) => ({
      id: `funder_fit:${v}`,
      label: `${tc("facets.groupFunderFit")}: ${v}`,
      onRemove: () => toggleMulti("funder_fit", v),
    })),
    ...topics.map((v) => ({
      id: `topic:${v}`,
      label: `${tc("facets.groupTopic")}: ${v}`,
      onRemove: () => toggleMulti("topic", v),
    })),
    ...publishers.map((v) => ({
      id: `publisher:${v}`,
      label: `${tc("facets.groupPublisher")}: ${v}`,
      onRemove: () => toggleMulti("publisher", v),
    })),
    ...(!active
      ? [
          {
            id: "active",
            label: t("toolbar.chipIncludeInactive"),
            onRemove: () => update({ active: undefined }),
          },
        ]
      : []),
    ...(!vouched
      ? [
          {
            id: "vouched",
            label: t("toolbar.chipIncludeUncurated"),
            onRemove: () => update({ vouched: undefined }),
          },
        ]
      : []),
  ];

  const switchView = (target: "browse" | "guide") => {
    if (target === view) return;
    if (target === "guide") {
      if (pathname.endsWith("/guide")) return;
      update({ view: "guide" });
    } else if (pathname.endsWith("/guide")) {
      startNavigationProgress();
      router.push(`/${inst}/`);
    } else {
      update({ view: undefined });
    }
  };

  return (
    <div className="mx-auto max-w-screen-2xl px-4 py-10">
      <Tabs value={view} onValueChange={switchView}>
        <header>
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h1 className="mb-2 text-3xl font-bold text-balance">
                {view === "guide" ? tg("header.heading") : t("hero.title")}
              </h1>
              <p className="max-w-2xl text-sm text-[var(--muted-foreground)]">
                {view === "guide"
                  ? t("hero.modeGuideIntro")
                  : t("hero.intro", { institution: site.name })}
              </p>
            </div>
            {view === "browse" && !hasFilters && !semanticMode && onboarding.dismissed && (
              <button
                type="button"
                onClick={onboarding.reopen}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
              >
                <HelpCircle aria-hidden className="size-3.5" />
                {t("hero.quickStartButton")}
              </button>
            )}
          </div>

          <PageTabs
            ariaLabel={t("hero.modeSwitchLabel")}
            items={[
              {
                value: "browse",
                label: t("hero.modeBrowse"),
                icon: <SlidersHorizontal aria-hidden className="size-3.5" />,
              },
              {
                value: "guide",
                label: t("hero.modeGuide"),
                icon: <Compass aria-hidden className="size-3.5" />,
              },
            ]}
            className="mb-5"
          />
        </header>

        <TabPanel value={view}>
          {view === "browse" && (
            <form
              className="mb-6 flex max-w-5xl flex-wrap gap-2 min-[960px]:flex-nowrap"
              onSubmit={(event) => {
                event.preventDefault();
                lastCommittedQ.current = input;
                update({ q: input || undefined });
              }}
            >
              <div className="relative w-full min-[560px]:w-auto min-[560px]:flex-1 min-[960px]:min-w-[24rem]">
                <Input
                  id={SEARCH_INPUT_ID}
                  value={input}
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") event.currentTarget.blur();
                  }}
                  placeholder={
                    semanticMode ? t("search.placeholderSemantic") : t("search.placeholder")
                  }
                  aria-label={t("search.inputLabel")}
                  // The API answers 422 for a search text above 200 characters.
                  maxLength={200}
                  className="pr-8"
                />
                {input === "" && (
                  <kbd
                    aria-hidden
                    className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded border border-[var(--border)] bg-[var(--muted)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)] [@media(hover:hover)_and_(pointer:fine)]:block"
                  >
                    /
                  </kbd>
                )}
                {input !== "" && (input !== spQ || isFetching) && (
                  <Loader2
                    aria-hidden
                    className="pointer-events-none absolute right-2.5 top-1/2 size-4 -translate-y-1/2 animate-spin text-[var(--muted-foreground)]"
                  />
                )}
              </div>
              {!semanticMode && (
                <select
                  aria-label={t("search.scopeLabel")}
                  title={t("search.scopeTitle")}
                  value={searchIn}
                  onChange={(event) => update({ search_in: event.target.value })}
                  className="h-10 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
                >
                  {SEARCH_IN_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {ts(o.labelKey)}
                    </option>
                  ))}
                </select>
              )}
              <span className="inline-flex items-center gap-1.5">
                <label className="flex min-h-11 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2.5 text-sm select-none min-[1024px]:h-10 min-[1024px]:min-h-0">
                  <input
                    type="checkbox"
                    className="size-4 accent-[var(--primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
                    checked={semanticMode}
                    onChange={(event) =>
                      update({ mode: event.target.checked ? "semantic" : undefined })
                    }
                  />
                  {t("search.semanticLabel")}
                </label>
                <InfoTip label={t("search.semanticLabel")} content={t("search.semanticTitle")} />
              </span>
              <Button type="submit" className="flex-1 min-[560px]:flex-none">
                <Search aria-hidden className="size-4" /> {t("search.submit")}
              </Button>
            </form>
          )}

          {view === "browse" && !hasFilters && !semanticMode && onboarding.visible && (
            <div className="mb-6">
              <OnboardingBanner
                inst={inst}
                instShort={instShort}
                onTryBrowse={() => {
                  onboarding.dismiss();
                  document.getElementById(SEARCH_INPUT_ID)?.focus();
                }}
                onTryGuided={() => {
                  onboarding.dismiss();
                  switchView("guide");
                }}
                onDismiss={onboarding.dismiss}
              />
            </div>
          )}

          {view === "guide" ? (
            <GuideWizard embedded />
          ) : (
            <>
              <FilterLayout
                filters={
                  <>
                    <div className="mb-3 border-b border-[var(--border)] pb-3">
                      <QualityToggles active={active} vouched={vouched} onToggle={toggleQuality} />
                    </div>
                    <FilterPanel
                      facets={facets}
                      selection={filterSelection}
                      onToggle={handleFacetToggle}
                      error={facetsError}
                      onRetry={() => facetsQuery.refetch()}
                      updating={facetsQuery.isFetching && !facetsQuery.isPending}
                    />
                  </>
                }
                activeCount={filterChips.length}
                onReset={hasFilters ? clearFilters : undefined}
                resetTitle={t("toolbar.resetTitle")}
                updating={facetsQuery.isFetching && !facetsQuery.isPending}
                headerSlot={
                  <div>
                    <p className="mb-1.5 text-xs font-semibold text-[var(--foreground)]">
                      {tc("facets.groupYourFunder")}
                    </p>
                    <FunderPicker fullWidth />
                  </div>
                }
                disabled={semanticMode}
              >
                {semanticMode && (
                  <div className="mb-3 max-w-md rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-3">
                    <QualityToggles active={active} vouched={vouched} onToggle={toggleQuality} />
                  </div>
                )}
                <ActiveFiltersBar
                  chips={filterChips}
                  onClearAll={clearFilters}
                  ariaLabel={tc("activeFilters.label")}
                  clearLabel={tc("activeFilters.clearAll")}
                  removeAriaPrefix={tc("activeFilters.remove")}
                />

                <Card className="relative overflow-hidden">
                  <LoadingBar active={isFetching} />
                  <CardContent className="pt-5">
                    <Pagination
                      data={data}
                      isFetching={isFetching}
                      stack={stack}
                      moveTo={moveTo}
                      toolbarSlot={
                        semanticMode ? (
                          <p className="text-xs text-[var(--muted-foreground)]">
                            {semantic
                              ? t("toolbar.semanticStatusActive")
                              : t("toolbar.semanticStatusPending")}
                          </p>
                        ) : (
                          <div className="flex min-w-0 flex-col items-start gap-1 text-sm min-[768px]:flex-row min-[768px]:items-center min-[768px]:gap-2">
                            <span className="inline-flex items-center gap-1">
                              <label
                                htmlFor="sort"
                                className="whitespace-nowrap text-xs text-[var(--muted-foreground)]"
                              >
                                {t("toolbar.sortBy")}
                              </label>
                              <InfoTip
                                label={t("toolbar.sortBy")}
                                content={t("toolbar.sortTitle")}
                              />
                            </span>
                            <select
                              id="sort"
                              value={sort}
                              onChange={(event) =>
                                update({ sort: event.target.value, dir: undefined })
                              }
                              className="h-9 w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm min-[768px]:w-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
                            >
                              {SORTS.map((s) => (
                                <option key={s.value} value={s.value}>
                                  {s.value === "institution_works"
                                    ? t("toolbar.sortInstitutionWorks", { inst: instShort })
                                    : ts(s.labelKey)}
                                </option>
                              ))}
                            </select>
                          </div>
                        )
                      }
                    />

                    <StatusMessage variant="error" className="pt-10 text-center">
                      {isError ? errorMessage(tc, error) : null}
                    </StatusMessage>
                    {isError ? (
                      <div className="pb-10 text-center">
                        <Button
                          variant="outline"
                          size="sm"
                          className="mt-3"
                          onClick={() => refetch()}
                        >
                          {t("error.retry")}
                        </Button>
                        {(cursor || sp.get("p")) && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="mt-3 ml-2"
                            onClick={() => update({})}
                          >
                            {t("error.backToPage1")}
                          </Button>
                        )}
                      </div>
                    ) : isPending ? (
                      <ListSkeletonRows rows={8} />
                    ) : rows.length === 0 ? (
                      <div className="py-10 text-center text-[var(--muted-foreground)]">
                        {spQ && !hasNonQueryFilters ? (
                          <>{t("empty.query", { query: spQ })}</>
                        ) : (
                          <>{hasNonQueryFilters ? t("empty.filters") : t("empty.plain")}</>
                        )}
                        {spQ && !semanticMode && (
                          <div className="mt-3">
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => update({ mode: "semantic" })}
                            >
                              {t("empty.trySemantic")}
                            </Button>
                          </div>
                        )}
                        {spQ && !hasNonQueryFilters && (
                          <p className="mt-4 text-sm">
                            {t("empty.crossHintLead")}{" "}
                            <Link
                              href={`/${inst}/author?q=${encodeURIComponent(spQ)}`}
                              className="underline underline-offset-2 hover:text-[var(--foreground)]"
                            >
                              {t("empty.crossAuthors", { query: spQ })}
                            </Link>
                            {" · "}
                            <Link
                              href={`/${inst}/funders?q=${encodeURIComponent(spQ)}`}
                              className="underline underline-offset-2 hover:text-[var(--foreground)]"
                            >
                              {t("empty.crossFunders", { query: spQ })}
                            </Link>
                          </p>
                        )}
                        {hasNonQueryFilters && (
                          <div className="mt-3">
                            <Button variant="outline" size="sm" onClick={clearFilters}>
                              {t("empty.clearFilters")}
                            </Button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <>
                        {data.fuzzy && spQ && (
                          <p className="mb-3 text-sm text-[var(--muted-foreground)]" role="status">
                            {t("table.fuzzy", { query: spQ })}
                          </p>
                        )}
                        <ul
                          className={
                            isFetching
                              ? "opacity-60 transition-opacity duration-150 md:hidden"
                              : "transition-opacity duration-150 md:hidden"
                          }
                          aria-label={t("table.listAria")}
                        >
                          {rows.map((row) => {
                            const pub = row.publisher_canonical ?? row.publisher_name;
                            const topicVal = row.primary_topic;
                            return (
                              <li
                                key={row.issn_l}
                                className="relative border-b border-[var(--border)] py-3 first:pt-0 last:border-0 last:pb-0"
                              >
                                <div className="flex items-start gap-2">
                                  <ShortlistToggle
                                    inst={inst}
                                    issnL={row.issn_l}
                                    title={row.title ?? row.issn_l}
                                    className="z-10 -ml-1"
                                  />
                                  <Link
                                    href={`/${inst}/journals/${row.issn_l}`}
                                    className="font-medium text-[var(--foreground)] underline-offset-2 after:absolute after:inset-0 after:content-[''] hover:text-[var(--primary-text)] hover:underline"
                                  >
                                    {row.title ?? row.issn_l}
                                  </Link>
                                </div>
                                <div className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                                  {pub ? (
                                    <Link
                                      href={`/${inst}/publisher/${encodeNamePath(pub)}`}
                                      className="relative z-10 underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                                    >
                                      {pub}
                                    </Link>
                                  ) : (
                                    t("table.unknownPublisher")
                                  )}
                                  {row.pub_type && row.pub_type !== "journal" && (
                                    <>
                                      {" · "}
                                      {pubTypeLabel(row.pub_type)}
                                    </>
                                  )}
                                  {row.license && (
                                    <>
                                      {" · "}
                                      {row.license}
                                    </>
                                  )}
                                  {topicVal && (
                                    <>
                                      {" · "}
                                      <Hint
                                        content={t("table.topicFilterTitle", { topic: topicVal })}
                                      >
                                        <button
                                          type="button"
                                          className="relative z-10 text-left underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                                          onClick={(event) => {
                                            event.stopPropagation();
                                            update({
                                              topic: (topics.includes(topicVal)
                                                ? topics
                                                : [...topics, topicVal]
                                              ).join("|"),
                                            });
                                          }}
                                        >
                                          {topicVal}
                                        </button>
                                      </Hint>
                                    </>
                                  )}
                                </div>
                                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                                  <DealBadge
                                    covered={row.deal_covered}
                                    capped={row.deal_cap_reached}
                                  />
                                  <FunderFitBadge
                                    status={row.funder_fit?.status ?? null}
                                    reasons={row.funder_fit?.reasons ?? []}
                                  />
                                  <OaTypeBadge oaType={row.oa_type} isOa={row.is_oa} />
                                </div>
                                <div className="mt-1 text-xs tabular-nums text-[var(--muted-foreground)]">
                                  {t("table.listWorks", {
                                    count: row.works.toLocaleString("en"),
                                    inst: instShort,
                                  })}
                                  {apcSummary(row).kind !== "none" && (
                                    <>
                                      {" · "}
                                      {t("table.apc")}: <ApcText apc={row} />
                                    </>
                                  )}
                                </div>
                                {row.why && (
                                  <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                                    {row.why}
                                  </p>
                                )}
                              </li>
                            );
                          })}
                        </ul>
                        <div
                          className={
                            isFetching
                              ? "hidden opacity-60 transition-opacity duration-150 md:block"
                              : "hidden transition-opacity duration-150 md:block"
                          }
                        >
                          <Table>
                            <caption className="sr-only">{t("table.resultsCaption")}</caption>
                            <TableHeader>
                              {table.getHeaderGroups().map((group) => (
                                <TableRow key={group.id}>
                                  {group.headers.map((header) => (
                                    <TableHead
                                      key={header.id}
                                      aria-sort={ariaSortFor(header.column.columnDef.meta)}
                                    >
                                      {flexRender(
                                        header.column.columnDef.header,
                                        header.getContext(),
                                      )}
                                    </TableHead>
                                  ))}
                                </TableRow>
                              ))}
                            </TableHeader>
                            <TableBody>
                              {table.getRowModel().rows.map((row) => {
                                const href = `/${inst}/journals/${row.original.issn_l}`;
                                return (
                                  <TableRow
                                    key={row.id}
                                    className={[
                                      "cursor-pointer",
                                      row.original.deal_covered
                                        ? "bg-emerald-50/80 hover:bg-emerald-100 dark:bg-emerald-400/[0.08] dark:hover:bg-emerald-400/[0.12]"
                                        : "",
                                    ].join(" ")}
                                    onClick={(event) => {
                                      if (event.metaKey || event.ctrlKey)
                                        window.open(href, "_blank", "noopener");
                                      else {
                                        startNavigationProgress();
                                        router.push(href);
                                      }
                                    }}
                                  >
                                    {row.getAllCells().map((cell) => (
                                      <TableCell key={cell.id}>
                                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                                      </TableCell>
                                    ))}
                                  </TableRow>
                                );
                              })}
                            </TableBody>
                          </Table>
                        </div>
                      </>
                    )}

                    <div className="mt-4 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
                      <span>
                        {data && rows.length > 0
                          ? t("footer.showing", {
                              start: String(pageStart),
                              end: String(pageStart + rows.length - 1),
                              total: data.total.toLocaleString("en"),
                            })
                          : ""}
                      </span>
                      <SourceNote
                        source={t("footer.sources")}
                        url="https://doaj.org"
                        howBuilt={tc("sourceNote.explain.journals")}
                        codes={[
                          "stats-window",
                          "openalex-coverage",
                          "institution-affiliation",
                          "doaj-canon",
                          "jct-coverage",
                          "issn-mapping",
                          ...(funder ? ["jisc-policy-currency"] : []),
                        ]}
                      />
                    </div>
                  </CardContent>
                </Card>
              </FilterLayout>
            </>
          )}
        </TabPanel>
      </Tabs>
    </div>
  );
}
