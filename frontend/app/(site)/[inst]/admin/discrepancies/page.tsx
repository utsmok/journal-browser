"use client";

import { DiscrepanciesSection } from "@/components/admin/sections/discrepancies-section";
import { useInstitution } from "@/hooks/use-institution";

export default function InstAdminDiscrepanciesPage() {
  const inst = useInstitution();
  return <DiscrepanciesSection inst={inst} />;
}
