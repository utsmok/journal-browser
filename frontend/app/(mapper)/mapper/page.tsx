import { fetchOrNotFound } from "@/lib/server-fetch";

import { ProjectList } from "./project-list";

/** Mapper project list. The backend 404s /mapper/status when
 * JB_ENABLE_MAPPER is off, which turns this route into a not-found. */
export default async function MapperProjectsPage() {
  await fetchOrNotFound({ path: "/mapper/status" }, 60);
  return <ProjectList />;
}
