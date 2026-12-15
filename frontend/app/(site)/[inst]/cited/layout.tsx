import { SectionMessages } from "@/i18n/section-messages";

/** Ships the message namespaces the cited page's client closure reads: the
 * page's own catalogue, the chart primitives' labels, and the namespaces of
 * reused shared widgets (states skeletons -> journals, the offset pager ->
 * collaborations, work links -> authors). */
export default function CitedLayout({ children }: { children: React.ReactNode }) {
  return (
    <SectionMessages
      namespaces={["authors", "charts", "cited", "citedUnits", "collaborations", "journals"]}
    >
      {children}
    </SectionMessages>
  );
}
