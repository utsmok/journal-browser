import type { Metadata } from "next";

import { KeysDialogHost } from "@/components/mapper/keys-dialog";
import { MapperGate } from "@/components/mapper/mapper-gate";
import { SectionMessages } from "@/i18n/section-messages";

export const metadata: Metadata = { robots: { index: false, follow: false } };

/** Full-screen mapper shell: no site header or footer, and one keys-dialog
 * host that every mapper page can open. Needs the admin login. */
export default function MapperLayout({ children }: { children: React.ReactNode }) {
  return (
    <SectionMessages
      namespaces={["admin", "mapper", "mapperWorkspace", "mapperResults", "mapperViews"]}
    >
      <div className="flex h-dvh flex-col">
        <MapperGate>
          {children}
          <KeysDialogHost />
        </MapperGate>
      </div>
    </SectionMessages>
  );
}
