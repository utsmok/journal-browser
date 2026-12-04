import type { Metadata } from "next";

import MarcoPage from "@/components/cited/marco/marco-page";

/** One-off answer page for a library colleague; not linked anywhere. */
export const metadata: Metadata = {
  title: "Voor Marco: geciteerde tijdschriften in UT-publicaties 2023 tot en met 2025",
  robots: { index: false, follow: false },
};

type MarcoRoute = {
  params: Promise<{ inst: string }>;
};

export default async function CitedMarcoPage({ params }: MarcoRoute) {
  const { inst } = await params;
  return <MarcoPage inst={inst} />;
}
