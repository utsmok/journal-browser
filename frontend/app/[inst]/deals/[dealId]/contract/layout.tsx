import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { type ContractTextOut, contractTextRequest } from "@/lib/api";
import { displayPublisherName } from "@/lib/deal-links";
import { docPage, instPage } from "@/lib/page-meta";
import { fetchOrNotFound } from "@/lib/server-fetch";

type ContractRoute = { params: Promise<{ inst: string; dealId: string }> };

/** The contract document, shared by this metadata and the page's server
 * render (React's request cache makes it one fetch). */
function loadContract(inst: string, dealId: string) {
  if (!/^\d+$/.test(dealId)) return Promise.resolve(null);
  return fetchOrNotFound<ContractTextOut>(contractTextRequest(inst, Number(dealId)));
}

export async function generateMetadata({ params }: ContractRoute): Promise<Metadata> {
  const { inst, dealId } = await params;
  const [t, doc] = await Promise.all([getTranslations("deals"), loadContract(inst, dealId)]);
  if (!doc) return instPage(inst, `/deals/${dealId}/contract`, undefined);
  const name =
    displayPublisherName(doc.publisher_name) || t("card.fallbackTitle", { id: doc.deal_id });
  return docPage(inst, `/deals/${dealId}/contract`, {
    title: t("contract.metaTitle", { name }),
  });
}

export default function ContractTextLayout({ children }: { children: React.ReactNode }) {
  return children;
}
