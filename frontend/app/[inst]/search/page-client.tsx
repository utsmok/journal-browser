"use client";

import { ExternalLink, Search } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { SourceNote } from "@/components/source-note";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useWorkSearch } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";

/** Topic search over the institution's works. OpenAlex ranks the results
 * on its servers; the browser only submits the query and renders the
 * mapped response. */
export default function WorksSearchPageClient() {
  const t = useTranslations("researchSearch");
  const inst = useInstitution();
  const site = useSiteMeta();
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const search = useWorkSearch(query || undefined);
  const result = search.data;
  const name = site.name ?? inst.toUpperCase();

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-8">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 className="text-2xl font-semibold">{t("title")}</h1>
        <SourceNote
          source={t("provenance.source")}
          codes={["openalex-semantic-search"]}
          howBuilt={t("provenance.howBuilt", { name })}
        />
      </div>
      <p className="mt-2 max-w-3xl text-sm text-[var(--muted-foreground)]">{t("lead", { name })}</p>

      <form
        className="mt-6 flex max-w-3xl gap-2"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(input.trim());
        }}
      >
        <label className="sr-only" htmlFor="work-search-q">
          {t("form.label")}
        </label>
        <Input
          id="work-search-q"
          type="search"
          value={input}
          minLength={2}
          maxLength={512}
          placeholder={t("form.placeholder")}
          onChange={(event) => setInput(event.target.value)}
        />
        {/* isPending stays true while the query is disabled (no query yet);
            isFetching is true only while a request is in flight. */}
        <Button type="submit" disabled={search.isFetching || input.trim().length < 2}>
          <Search aria-hidden className="size-4 shrink-0" />
          {search.isFetching ? t("form.submitting") : t("form.submit")}
        </Button>
      </form>

      <div className="mt-8">
        {result && !result.available && (
          <Card>
            <CardContent className="p-4 text-sm">
              {result.budget_exhausted ? t("status.budget") : t("status.unavailable")}
            </CardContent>
          </Card>
        )}

        {result?.available && (
          <div className="grid gap-6 lg:grid-cols-[2fr,1fr]">
            <section aria-labelledby="work-results-heading">
              <div className="flex flex-wrap items-baseline gap-x-3">
                <h2 id="work-results-heading" className="text-lg font-semibold">
                  {t("results.heading")}
                </h2>
                {typeof result.total === "number" && (
                  <span className="text-sm text-[var(--muted-foreground)]">
                    {t("results.count", { total: result.total })}
                  </span>
                )}
              </div>
              {result.fallback_used && (
                <p className="mt-2 text-sm text-[var(--muted-foreground)]">
                  {t("status.fallback")}
                </p>
              )}
              {(result.items ?? []).length === 0 ? (
                <p className="mt-4 text-sm">{t("results.empty")}</p>
              ) : (
                <ul className="mt-4 space-y-3">
                  {(result.items ?? []).map((item) => (
                    <li key={item.w_id ?? item.doi ?? item.title}>
                      <Card>
                        <CardContent className="p-4">
                          <p className="font-medium">{item.title}</p>
                          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                            {[
                              item.year,
                              item.venue_name,
                              typeof item.cited_by_count === "number"
                                ? t("results.citedBy", { count: item.cited_by_count })
                                : null,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </p>
                          <div className="mt-2 flex flex-wrap items-center gap-2">
                            {item.in_pure && (
                              <Badge variant="secondary">{t("results.inPure")}</Badge>
                            )}
                            {item.doi && (
                              <a
                                href={`https://doi.org/${item.doi}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex min-h-11 items-center gap-0.5 text-xs text-[var(--primary-text)] underline-offset-2 hover:underline min-[1024px]:min-h-0"
                              >
                                {item.doi}
                                <ExternalLink aria-hidden className="size-3" />
                              </a>
                            )}
                          </div>
                        </CardContent>
                      </Card>
                    </li>
                  ))}
                </ul>
              )}
              {result.unmapped > 0 && (
                <p className="mt-3 text-sm text-[var(--muted-foreground)]">
                  {t("results.unmappedNote", { count: result.unmapped })}
                </p>
              )}
            </section>

            <section aria-labelledby="journal-rollup-heading">
              <h2 id="journal-rollup-heading" className="text-lg font-semibold">
                {t("journals.heading")}
              </h2>
              {(result.journals ?? []).length === 0 ? (
                <p className="mt-3 text-sm">{t("journals.empty")}</p>
              ) : (
                <ul className="mt-3 space-y-2">
                  {(result.journals ?? []).map((journal) => (
                    <li key={journal.issn_l}>
                      <Card>
                        <CardContent className="p-3 text-sm">
                          {journal.in_directory ? (
                            <Link
                              href={`/${inst}/journals/${journal.issn_l}`}
                              className="font-medium underline-offset-2 hover:underline"
                            >
                              {journal.title ?? journal.issn_l}
                            </Link>
                          ) : (
                            <span className="font-medium">{journal.title ?? journal.issn_l}</span>
                          )}
                          <span className="mt-0.5 block text-xs text-[var(--muted-foreground)]">
                            {t("journals.count", { count: journal.work_count })}
                          </span>
                          {(journal.deals ?? []).map((deal) => (
                            <Badge
                              key={deal.consortium ?? deal.publisher ?? "deal"}
                              variant="secondary"
                              className="mr-1 mt-1"
                            >
                              {t("journals.dealCovered", {
                                name: deal.consortium ?? deal.publisher ?? "",
                              })}
                            </Badge>
                          ))}
                        </CardContent>
                      </Card>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
