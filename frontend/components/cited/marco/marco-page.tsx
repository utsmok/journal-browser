"use client";

import { Download, Loader2 } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import * as React from "react";

import { CitedError, pct } from "@/components/cited/shared";
import {
  CITED_DEFAULTS,
  defaultCitingWindow,
  incompleteYearsLabel,
  writeCitedParams,
  type CitedParams,
} from "@/components/cited/cited-params";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedCocitation, useCitedCoverage, useCitedJournals } from "@/hooks/use-api";
import {
  ApiError,
  citedCocitationCsvHref,
  citedReferencesExport,
  citedReferencesQuery,
  downloadCitedFile,
  type CitedSearchParams,
} from "@/lib/api";
import { formatInt } from "@/lib/format";

const ITC = "Faculty of Geo-Information Science and Earth Observation";
const EEMCS = "Faculty of Electrical Engineering, Mathematics and Computer Science";

const TOP = { sort: "references", dir: "desc", offset: 0, limit: 15 } as const;

/** Every dashboard link opens the current URL model; writeCitedParams
 * keeps tab, view and filters consistent with readCitedParams. The
 * defaults fill `unit` and `pick`, which the links never set. */
const dashHref = (inst: string, p: Partial<CitedParams>) =>
  `/${inst}/cited?${writeCitedParams({ ...CITED_DEFAULTS, ...p })}`;

const linkClass =
  "inline-flex min-h-11 items-center text-sm text-[var(--primary-text)] underline-offset-2 hover:underline min-[1024px]:min-h-0";

function Section({
  id,
  title,
  children,
}: {
  id: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="mt-8">
      <h2 id={id} className="text-base font-semibold">
        {title}
      </h2>
      <div className="mt-2">{children}</div>
    </section>
  );
}

function CoverageBlock({ cy, partial }: { cy: string; partial: boolean }) {
  const t = useTranslations("cited");
  const coverage = useCitedCoverage(partial ? { cy, partial: true } : { cy });
  const rows = coverage.data?.rows ?? [];
  return (
    <Card className="relative overflow-hidden">
      <LoadingBar active={coverage.isFetching && !coverage.isPending} />
      <CardContent className="pt-6">
        {coverage.isPending && <ListSkeletonRows rows={4} />}
        {coverage.isError && <CitedError error={coverage.error} retry={() => coverage.refetch()} />}
        {coverage.data && (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead hint={t("marco.yearHint")}>Publicatiejaar</TableHead>
                <TableHead className="text-right" hint={t("marco.pureHint")}>
                  Pure publicaties
                </TableHead>
                <TableHead className="text-right" hint={t("marco.doiHint")}>
                  Met DOI
                </TableHead>
                <TableHead className="text-right" hint={t("marco.matchedHint")}>
                  Gevonden in OpenAlex
                </TableHead>
                <TableHead className="text-right" hint={t("marco.withRefsHint")}>
                  Met referenties
                </TableHead>
                <TableHead className="text-right" hint={t("marco.refsHint")}>
                  Referenties
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.year}>
                  <TableCell>{row.year}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatInt(row.pure_works)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatInt(row.with_doi)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatInt(row.openalex_matched)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatInt(row.with_references)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatInt(row.references)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function DownloadList({
  inst,
  label,
  filters,
}: {
  inst: string;
  label: string;
  filters: CitedSearchParams;
}) {
  const t = useTranslations("cited");
  const query = citedReferencesQuery(filters);
  const [busy, setBusy] = React.useState<"excel" | "csv" | null>(null);
  const [failed, setFailed] = React.useState(false);
  const [refused, setRefused] = React.useState<NonNullable<ApiError["tooLarge"]> | null>(null);

  const download = async (kind: "excel" | "csv") => {
    setBusy(kind);
    setFailed(false);
    setRefused(null);
    try {
      const request = citedReferencesExport(inst, kind, query, []);
      await downloadCitedFile(request.path, request.query, request.body);
    } catch (err) {
      if (err instanceof ApiError && err.tooLarge) {
        setRefused(err.tooLarge);
      } else {
        setFailed(true);
      }
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="w-16 text-sm font-medium">{label}</span>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void download("excel")}
          disabled={busy !== null}
        >
          {busy === "excel" ? (
            <Loader2 aria-hidden className="size-3.5 animate-spin" />
          ) : (
            <Download aria-hidden className="size-3.5 shrink-0" />
          )}
          Excel
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void download("csv")}
          disabled={busy !== null}
        >
          {busy === "csv" ? (
            <Loader2 aria-hidden className="size-3.5 animate-spin" />
          ) : (
            <Download aria-hidden className="size-3.5 shrink-0" />
          )}
          CSV
        </Button>
      </div>
      {refused && (
        <p role="alert" className="text-xs text-[var(--destructive)]">
          {t("tabs.citing.download.tooLarge", {
            count: formatInt(refused.count),
            limit: formatInt(refused.limit),
          })}
        </p>
      )}
      {failed && (
        <p role="alert" className="text-xs text-[var(--destructive)]">
          {t("tabs.citing.download.downloadError")}
        </p>
      )}
    </div>
  );
}

function JournalsBlock({
  title,
  filters,
  dashboardHref,
  withRelative = false,
}: {
  title: string;
  filters: CitedSearchParams;
  dashboardHref: string;
  withRelative?: boolean;
}) {
  const t = useTranslations("cited");
  const journals = useCitedJournals(filters, "references", TOP);
  const rows = journals.data?.rows ?? [];
  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <Link href={dashboardHref} className={linkClass}>
          Bekijk in dashboard
        </Link>
      </div>
      <Card className="relative mt-2 overflow-hidden">
        <LoadingBar active={journals.isFetching && !journals.isPending} />
        <CardContent className="pt-6">
          {journals.isPending && <ListSkeletonRows rows={5} />}
          {journals.isError && (
            <CitedError error={journals.error} retry={() => journals.refetch()} />
          )}
          {journals.data && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead hint={t("marco.journalHint")}>Journal</TableHead>
                  <TableHead hint={t("marco.publisherHint")}>Uitgever</TableHead>
                  <TableHead className="text-right" hint={t("marco.journalRefsHint")}>
                    Referenties
                  </TableHead>
                  <TableHead className="text-right" hint={t("marco.shareHint")}>
                    Aandeel
                  </TableHead>
                  {withRelative && (
                    <TableHead className="text-right" hint={t("marco.relShareHint")}>
                      Relatief t.o.v. UT
                    </TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.source_id}>
                    <TableCell className="max-w-72 truncate">{row.name ?? row.source_id}</TableCell>
                    <TableCell className="max-w-52 truncate text-[var(--muted-foreground)]">
                      {row.publisher_name ?? ""}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatInt(row.references)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{pct(row.share)}</TableCell>
                    {withRelative && (
                      <TableCell className="text-right tabular-nums">
                        {row.relative_share != null ? `${row.relative_share.toFixed(1)}x` : "—"}
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function CocitationBlock({
  inst,
  title,
  issn,
  filters,
}: {
  inst: string;
  title: string;
  issn: string;
  filters: CitedSearchParams;
}) {
  const t = useTranslations("cited");
  const cocitation = useCitedCocitation(filters, issn, "works");
  const rows = (cocitation.data?.rows ?? []).slice(0, 10);
  const overlap = cocitation.data?.overlap ?? null;
  const dashHrefLocal = dashHref(inst, {
    tab: "explore",
    view: "cocitation",
    focus: issn,
    filters,
  });
  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <GapCsvButton
            href={citedCocitationCsvHref(inst, filters, 200)}
            label="Paren als CSV (top 200)"
          />
          <Link href={dashHrefLocal} className={linkClass}>
            Open in dashboard
          </Link>
        </div>
      </div>
      <Card className="relative mt-2 overflow-hidden">
        <LoadingBar active={cocitation.isFetching && !cocitation.isPending} />
        <CardContent className="pt-6">
          {cocitation.isPending && <ListSkeletonRows rows={5} />}
          {cocitation.isError && (
            <CitedError error={cocitation.error} retry={() => cocitation.refetch()} />
          )}
          {cocitation.data && rows.length === 0 && (
            <p className="text-xs text-[var(--muted-foreground)]">
              Onder deze filters zijn geen journals samen met dit journal geciteerd.
            </p>
          )}
          {cocitation.data && rows.length > 0 && (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-8" hint={t("marco.rankHint")}>
                      #
                    </TableHead>
                    <TableHead hint={t("marco.cocitJournalHint")}>Journal</TableHead>
                    <TableHead className="text-right" hint={t("marco.coCitingHint")}>
                      Samen geciteerd door
                    </TableHead>
                    <TableHead className="text-right" hint={t("marco.cosineHint")}>
                      Cosine
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row, i) => (
                    <TableRow key={row.source_id}>
                      <TableCell className="tabular-nums text-[var(--muted-foreground)]">
                        {i + 1}
                      </TableCell>
                      <TableCell className="max-w-72">
                        <span className="font-medium">{row.name ?? row.source_id}</span>
                        <span className="block max-w-72 truncate text-xs text-[var(--muted-foreground)]">
                          {row.publisher_name ?? ""}
                        </span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatInt(row.co_citing_works)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {row.cosine.toFixed(3)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {overlap && (
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  Van de top 10 staan er {overlap.shared} ook in de lijst op tekstgelijkenis.
                </p>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/** One-off answer page for Marco about cited journals in UT publications. */
export default function MarcoPage({ inst }: { inst: string }) {
  const t = useTranslations("cited");
  const [partial, setPartial] = React.useState(false);
  const currentYear = new Date().getFullYear();
  const completeMax = currentYear - 1;
  const cy = defaultCitingWindow("overview", completeMax, undefined, partial) ?? "2023-2025";
  const baseAll: CitedSearchParams = partial ? { cy, partial: true } : { cy };
  const utJournalFilters: CitedSearchParams = { ...baseAll, stype: ["journal"] };
  const itcAllFilters: CitedSearchParams = { ...baseAll, level: "faculty", units: [ITC] };
  const eemcsAllFilters: CitedSearchParams = { ...baseAll, level: "faculty", units: [EEMCS] };
  const itcJournalFilters: CitedSearchParams = {
    ...utJournalFilters,
    level: "faculty",
    units: [ITC],
  };
  const eemcsJournalFilters: CitedSearchParams = {
    ...utJournalFilters,
    level: "faculty",
    units: [EEMCS],
  };

  return (
    <div className="mx-auto max-w-screen-2xl px-4 py-10">
      <header>
        <h1 className="text-3xl font-bold text-balance">
          Voor Marco: geciteerde journals in UT-publicaties ({cy.replace("-", " tot en met ")})
        </h1>
        <label className="mt-3 inline-flex cursor-pointer items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={partial}
            onChange={(e) => setPartial(e.target.checked)}
            className="size-3.5 accent-[var(--primary)]"
          />
          {t("citingWindow.includePartial", {
            years: incompleteYearsLabel(currentYear, completeMax, currentYear),
          })}
        </label>
        <p className="mt-3 max-w-prose text-sm">
          OpenAlex bevat de referentielijsten van UT-publicaties en koppelt elke referentie aan een
          journal met titel, ISSN-L en uitgever. Die stap deed je eerder zelf met je eigen
          bronnentabel, en die is dus niet meer nodig.
        </p>
        <p className="mt-2 max-w-prose text-sm">
          Op deze pagina staat hoe volledig de data is, de downloads voor heel de UT en voor ITC en
          EEMCS apart, de meest geciteerde journals, en twee co-citatievoorbeelden. Alle getallen
          komen live uit dezelfde database als het dashboard, met publicatiejaren{" "}
          {cy.replace("-", " tot en met ")}.
        </p>
        <p className="mt-2 max-w-prose text-sm">
          De faculteitsindeling komt nu uit de organisatorische eenheden die Pure bij elke
          publicatie vastlegt, waardoor meer publicaties onder een faculteit vallen dan voorheen.
        </p>
      </header>

      <Section id="marco-coverage" title="Volledigheid">
        <p className="mb-3 max-w-prose text-sm">
          De tabel laat per publicatiejaar zien hoeveel UT-publicaties Pure kent, hoeveel een DOI
          hebben, hoeveel OpenAlex daarbij heeft gevonden, en hoeveel daarvan een referentielijst
          hebben. Publicaties zonder referentielijst in OpenAlex kunnen niet meegeteld worden.
        </p>
        <CoverageBlock cy={cy} partial={partial} />
        <p className="mt-3 max-w-prose text-sm">
          Een steekproef van 79 UT-artikelen en conferentiebijdragen uit 2024 met open
          Crossref-referentielijsten geeft 2.939 referenties in OpenAlex tegen 3.137 bij Crossref,
          ongeveer 94%. Van de Crossref-referenties heeft 54% een veld met een journaltitel en heeft
          17% geen DOI. Journals toewijzen via OpenAlex levert dus een completere tabel op dan
          referentiestrings uitlezen, ook al mist OpenAlex ongeveer 6% van de referenties. Van 100
          publicaties zonder referenties in OpenAlex had geen enkele publicatie referenties bij
          Crossref.
        </p>
      </Section>

      <Section id="marco-downloads" title="Downloads">
        <p className="max-w-prose text-sm">
          De bestanden bevatten alle referenties van de gekozen selectie. Het Excel-bestand voor
          heel de UT is ongeveer 100 MB. Als niemand de selectie eerder downloadde, duurt het maken
          ongeveer een minuut; daarna gaan herhaalde downloads direct. Een download bevat hooguit
          750.000 referenties in Excel (250.000 in CSV). Een grotere selectie weigert de server:
          kies dan minder jaren of een kleinere eenheid.
        </p>
        <div className="mt-3 flex flex-col gap-2">
          <DownloadList inst={inst} label="UT" filters={baseAll} />
          <DownloadList inst={inst} label="ITC" filters={itcAllFilters} />
          <DownloadList inst={inst} label="EEMCS" filters={eemcsAllFilters} />
        </div>
        <ul className="mt-4 max-w-prose list-disc space-y-1 pl-5 text-sm">
          <li>
            references, een rij per referentie. De kolommen citing_journal_title en citing_issn_l
            geven het journal waarin de UT-publicatie verscheen; journal_title en issn_l het journal
            van het geciteerde werk.
          </li>
          <li>
            per_doi, het formaat dat je vroeg. Een rij per UT-DOI met alle journals in een cel,
            gescheiden door het teken ¦, en met de titel en het ISSN-L van het journal waarin de
            UT-publicatie verscheen.
          </li>
          <li>
            citing_journals, een rij per journal waarin de UT-publicaties verschenen, met het aantal
            UT-publicaties, hun referenties, het aantal referenties per publicatie, het aantal
            geciteerde journals en het aandeel met leestoegang.
          </li>
          <li>
            unmatched, met DOIs die geen rijen opleveren. Dit blad verschijnt alleen als je een
            eigen DOI-lijst meestuurt.
          </li>
          <li>coverage en about, met de volledigheid per jaar en toelichting.</li>
        </ul>
        <p className="mt-3 max-w-prose text-sm">
          Conferentiebijdragen en boekhoofdstukken hebben geen journal. Zij staan met de naam van
          hun OpenAlex-bron, zoals de proceedings of de boekenreeks, en zonder ISSN-L in de kolom.
          Publicaties zonder bron blijven leeg.
        </p>
        <p className="mt-3 max-w-prose text-sm">
          Heb je een eigen DOI-lijst, plak die dan in het dashboard op de tab{" "}
          <Link
            href={dashHref(inst, { tab: "explore", view: "citing", filters: baseAll })}
            className="underline underline-offset-2"
          >
            Citing works
          </Link>{" "}
          en download daar hetzelfde werkboek voor precies jouw lijst.
        </p>
      </Section>

      <Section id="marco-top" title="Meest geciteerde journals">
        <p className="mb-3 max-w-prose text-sm">
          De tabellen tonen per selectie de 15 journals met de meeste referenties. De kolom Relatief
          t.o.v. UT deelt het aandeel van een journal binnen de faculteit door het aandeel binnen
          heel de UT. Een waarde van 6.5x betekent dat het journal binnen de faculteit een 6,5 keer
          zo groot aandeel van de referenties heeft als binnen de hele UT. De top 15 van een
          faculteit bestaat vooral uit journals die die faculteit veel vaker citeert dan de rest van
          de UT, dus waarden boven 1 zijn daar normaal. Een waarde onder 1, zoals bij Nature voor
          EEMCS, betekent dat de faculteit het journal relatief minder citeert. Het relatieve
          aandeel blijft leeg als de selectie minder dan 20 referenties telt, omdat de vergelijking
          dan te onzeker is. Alleen bronnen van het type journal staan in de lijst.
        </p>
        <div className="flex flex-col gap-6">
          <JournalsBlock
            title="Universiteit Twente"
            filters={utJournalFilters}
            dashboardHref={dashHref(inst, {
              tab: "explore",
              view: "journals",
              filters: utJournalFilters,
            })}
          />
          <JournalsBlock
            title="ITC"
            filters={itcJournalFilters}
            dashboardHref={dashHref(inst, {
              tab: "units",
              filters: itcAllFilters,
            })}
            withRelative
          />
          <JournalsBlock
            title="EEMCS"
            filters={eemcsJournalFilters}
            dashboardHref={dashHref(inst, {
              tab: "units",
              filters: eemcsAllFilters,
            })}
            withRelative
          />
        </div>
      </Section>

      <Section id="marco-cocitation" title="Co-citatie">
        <p className="mb-3 max-w-prose text-sm">
          Twee journals zijn co-geciteerd wanneer een UT-publicatie beide citeert. Vaak samen
          voorkomen betekent meestal dat de journals over hetzelfde vakgebied gaan. Met het filter
          op faculteit beperk je de berekening tot de publicaties van die faculteit, zoals in je
          oude matrices per ITC of EEMCS.
        </p>
        <div className="flex flex-col gap-6">
          <CocitationBlock
            inst={inst}
            title="ITC, focus Remote Sensing of Environment"
            issn="0034-4257"
            filters={itcJournalFilters}
          />
          <CocitationBlock
            inst={inst}
            title="EEMCS, focus IEEE Transactions on Automatic Control"
            issn="0018-9286"
            filters={eemcsJournalFilters}
          />
        </div>
      </Section>

      <Section id="marco-caveats" title="Kanttekeningen">
        <ul className="max-w-prose list-disc space-y-1 pl-5 text-sm">
          <li>
            Referentielijsten in OpenAlex zijn niet overal compleet, vooral bij conferentiebijdragen
            en oudere publicaties.
          </li>
          <li>
            OpenAlex koppelt referenties aan bronrecords, niet alleen aan journals. Boekenreeksen en
            conferentieproceedings kunnen dus ook in de lijsten staan. In het dashboard filter je op
            brontype.
          </li>
          <li>
            Citeren is een benadering van lezen. De getallen tonen vraag naar toegang, geen
            bevestigde lezers.
          </li>
          <li>De getallen op deze pagina zijn de actuele stand van de database.</li>
        </ul>
      </Section>
    </div>
  );
}
