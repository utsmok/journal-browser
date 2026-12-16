"use client";

/**
 * The Results tab of the search workspace (docs/dev/lit-wizard/
 * REVAMP.md): run status, suggestions, toolbar, bulk actions and the
 * active view. All state lives in ResultsViewProvider (mounted by the
 * workspace shell around this pane and the details panel); every part
 * acts through useResultActions(projectId) with the id from useProject.
 */
import BulkBar from "@/components/mapper/results/bulk-bar";
import ListRows from "@/components/mapper/results/list";
import StatusLine from "@/components/mapper/results/status-line";
import SuggestionsStrip from "@/components/mapper/results/suggestions";
import TableRows from "@/components/mapper/results/table";
import Toolbar from "@/components/mapper/results/toolbar";
import ClustersView from "@/components/mapper/results/views/clusters";
import NetworkView from "@/components/mapper/results/views/network";
import OverviewView from "@/components/mapper/results/views/overview";
import TimelineView from "@/components/mapper/results/views/timeline";
import { useResultsView } from "@/lib/mapper/results";

export default function ResultsPane() {
  const { view } = useResultsView();

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
      <StatusLine />
      <SuggestionsStrip />
      <Toolbar />
      <BulkBar />
      <div className="min-h-0 flex-1">
        {view === "list" ? (
          <ListRows />
        ) : view === "table" ? (
          <TableRows />
        ) : view === "network" ? (
          <NetworkView />
        ) : view === "clusters" ? (
          <ClustersView />
        ) : view === "timeline" ? (
          <TimelineView />
        ) : (
          <OverviewView />
        )}
      </div>
    </div>
  );
}
