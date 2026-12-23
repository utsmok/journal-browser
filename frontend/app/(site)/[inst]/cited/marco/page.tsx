import type { Metadata } from "next";
import { notFound } from "next/navigation";

import MarcoPage from "@/components/cited/marco/marco-page";

/** One-off answer page for a library colleague; not linked anywhere. */
export const metadata: Metadata = {
  title: "Voor Marco: geciteerde journals in UT-publicaties 2023 tot en met 2025",
  robots: { index: false, follow: false },
};

type MarcoRoute = {
  params: Promise<{ inst: string }>;
};

export default async function CitedMarcoPage({ params }: MarcoRoute) {
  const { inst } = await params;
  // The page is written for UT publications, so any other institution gets the not-found page.
  if (inst !== "ut") notFound();
  return <MarcoPage inst={inst} />;
}
