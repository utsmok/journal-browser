import { SectionMessages } from "@/i18n/section-messages";

export default function WorksSearchLayout({ children }: { children: React.ReactNode }) {
  return <SectionMessages namespaces={["researchSearch"]}>{children}</SectionMessages>;
}
