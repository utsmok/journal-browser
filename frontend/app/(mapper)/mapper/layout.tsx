import { KeysDialogHost } from "@/components/mapper/keys-dialog";
import { SectionMessages } from "@/i18n/section-messages";

/** Full-screen mapper shell: no site header or footer, and one keys-dialog
 * host that every mapper page can open. */
export default function MapperLayout({ children }: { children: React.ReactNode }) {
  return (
    <SectionMessages namespaces={["mapper", "mapperWorkspace", "mapperResults", "mapperViews"]}>
      <div className="flex h-dvh flex-col">
        {children}
        <KeysDialogHost />
      </div>
    </SectionMessages>
  );
}
