import { notFound } from "next/navigation";

import { type ContractTextOut, contractTextRequest } from "@/lib/api";
import { fetchOrNotFound } from "@/lib/server-fetch";

import ContractTextView from "./view";

type ContractRoute = { params: Promise<{ inst: string; dealId: string }> };

/** One deal's stored contract text (the offline Docling conversion of the
 * contract PDF). An unknown deal, or one with no stored text, is a real 404. */
export default async function ContractTextPage({ params }: ContractRoute) {
  const { inst, dealId } = await params;
  if (!/^\d+$/.test(dealId)) notFound();
  const doc = await fetchOrNotFound<ContractTextOut>(contractTextRequest(inst, Number(dealId)));
  if (!doc) throw new Error(`contract text for deal ${dealId} failed to load`);
  return <ContractTextView inst={inst} doc={doc} />;
}
