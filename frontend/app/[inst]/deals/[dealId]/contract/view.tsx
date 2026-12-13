"use client";

import { ArrowLeft, ExternalLink } from "lucide-react";
import { useTranslations } from "next-intl";
import Link from "next/link";

import { BlockContent } from "@/components/docs/markdown";
import { type ContractTextOut } from "@/lib/api";
import { displayPublisherName } from "@/lib/deal-links";
import { formatDate } from "@/lib/format";

/** Docling leaves HTML comments (`<!-- image -->`) in the markdown; they
 * carry no content, so drop comment-only paragraphs at the source. */
const COMMENT_ONLY = /^\s*<!--[\s\S]*?-->\s*$/;

/** The stored contract text as a readable page: the docs renderer's blocks,
 * a link to the original PDF, and the conversion date. */
export default function ContractTextView({ inst, doc }: { inst: string; doc: ContractTextOut }) {
  const t = useTranslations("deals");
  const title =
    displayPublisherName(doc.publisher_name) || t("card.fallbackTitle", { id: doc.deal_id });
  const blocks = doc.blocks.filter(
    (block) => !(block.type === "paragraph" && COMMENT_ONLY.test(block.text)),
  );
  return (
    <div className="mx-auto max-w-screen-2xl px-4 py-10">
      <Link
        href={`/${inst}/deals`}
        className="inline-flex min-h-11 items-center gap-1 text-sm text-[var(--primary-text)] hover:underline min-[1024px]:min-h-0"
      >
        <ArrowLeft aria-hidden className="size-3.5" />
        {t("contract.back")}
      </Link>
      <h1 className="mt-3 text-3xl font-bold text-balance">{title}</h1>
      <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-[var(--muted-foreground)]">
        {doc.contract_url && (
          <a
            href={doc.contract_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[var(--primary-text)] hover:underline"
          >
            {t("contract.originalPdf")} <ExternalLink aria-hidden className="size-3" />
          </a>
        )}
        {doc.converted_at && (
          <span>{t("contract.converted", { date: formatDate(doc.converted_at) })}</span>
        )}
      </p>
      <article className="mt-8 max-w-prose space-y-3 text-sm leading-relaxed [&_h2]:text-balance [&_h3]:text-balance [&_p]:text-pretty [&_p]:[overflow-wrap:anywhere] [&_li]:text-pretty [&_li]:[overflow-wrap:anywhere]">
        {blocks.map((block) => (
          <BlockContent key={block.key} block={block} />
        ))}
      </article>
    </div>
  );
}
