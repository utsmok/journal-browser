import { fetchOrNotFound } from "@/lib/server-fetch";

import { WorkspaceClient } from "@/components/mapper/workspace/workspace-client";

/** Mapper workspace. The status gate 404s when the backend flag is off. */
export default async function MapperProjectPage({
  params,
}: {
  params: Promise<{ project: string }>;
}) {
  const { project } = await params;
  await fetchOrNotFound({ path: "/mapper/status" }, 60);
  return <WorkspaceClient projectId={project} />;
}
