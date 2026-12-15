"use client";

import * as React from "react";

import { ApiError, mapperPatch, mapperPost } from "@/lib/mapper/api";
import { jobStage } from "@/lib/mapper/use-job";
import type { MapperJob } from "@/lib/mapper/api";
import { useProject } from "@/components/mapper/workspace/project-context";
import { readVocabulary } from "@/lib/mapper/vocabulary";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatInt } from "@/lib/format";

/** One axis of the map spec. Unknown keys (scale, notes, patterns, …) ride
 * along untouched; the editor only writes the fields it shows. */
export type Axis = {
  id: string;
  label?: string;
  query?: string;
  terms?: string[];
  abstraction?: string;
  kind?: string;
  statement?: string;
  [key: string]: unknown;
};

export type MapSpec = {
  rows: Axis[];
  columns: Axis[];
  probes: Axis[];
  calibration?: {
    min_expected?: number;
    gap_papers?: number;
    deficit_ratio?: number;
    surplus_ratio?: number;
  };
  [key: string]: unknown;
};

export type HarvestSummary = {
  specHash: string | null;
  specChanged: boolean;
  cells: number;
  works: number;
  instDois: number;
} | null;

export type Price = { calls: Record<string, number>; usd: number };

const ABSTRACTIONS = ["in silico", "in vitro", "ex vivo", "in vivo", "clinical"];
const KINDS = ["device", "organ"];

const selectClass =
  "h-11 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 py-2 text-base focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:h-10 min-[1024px]:text-sm";

const slugify = (label: string, used: Set<string>): string => {
  const base =
    label
      .toLowerCase()
      .replaceAll(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 40) || "axis";
  let id = base;
  let n = 2;
  while (used.has(id)) {
    id = `${base.slice(0, 38)}-${n}`;
    n += 1;
  }
  used.add(id);
  return id;
};

/** The map stage's spec editor: rows (approaches), columns (targets) and
 * probes with their query clauses, the calibration knobs, live validation
 * from POST map/spec/validate, the harvest price preview, and the harvest /
 * build job buttons. Saves via PATCH /projects/{id} `map_spec`. */
export function SpecEditor({
  projectId,
  spec,
  errors,
  price,
  harvest,
  hasInstitution,
  onSaved,
  startHarvest,
  startBuild,
  job,
  jobRunning,
}: {
  projectId: string;
  spec: MapSpec;
  errors: string[];
  price: Price | null;
  harvest: HarvestSummary;
  hasInstitution: boolean;
  onSaved: () => void;
  startHarvest: () => void;
  startBuild: () => void;
  job: MapperJob | null;
  jobRunning: boolean;
}) {
  const [draft, setDraft] = React.useState<MapSpec>(() => structuredClone(spec));
  const [validateErrors, setValidateErrors] = React.useState<string[] | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [message, setMessage] = React.useState<string | null>(null);
  const dirtyRef = React.useRef<MapSpec | null>(null);

  React.useEffect(() => {
    setDraft(structuredClone(spec));
  }, [spec]);

  // Debounced live validation of the draft; the saved spec's own errors come
  // from the GET /map response and are always visible.
  React.useEffect(() => {
    dirtyRef.current = draft;
    const timer = setTimeout(async () => {
      const current = dirtyRef.current;
      if (!current) return;
      try {
        const out = await mapperPost<{ errors: string[] }>(
          `/projects/${projectId}/map/spec/validate`,
          { spec: current },
        );
        if (dirtyRef.current === current) setValidateErrors(out.errors);
      } catch {
        // validation is advisory; the save path reports real failures
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [draft, projectId]);

  const shownErrors = validateErrors ?? errors;

  const save = async () => {
    setSaving(true);
    setMessage(null);
    try {
      await mapperPatch(`/projects/${projectId}`, { map_spec: draft });
      setMessage("Saved.");
      onSaved();
    } catch (err) {
      setMessage(
        err instanceof ApiError && err.status === 400
          ? "The specification has errors; fix them first."
          : "The specification could not be saved.",
      );
    } finally {
      setSaving(false);
    }
  };

  const setAxis = (list: "rows" | "columns" | "probes", index: number, patch: Partial<Axis>) => {
    setDraft((cur) => {
      const next = {
        ...cur,
        [list]: cur[list].map((a, i) => (i === index ? { ...a, ...patch } : a)),
      };
      return next;
    });
  };

  const addAxis = (list: "rows" | "columns" | "probes") => {
    setDraft((cur) => {
      const used = new Set([...cur.rows, ...cur.columns, ...cur.probes].map((a) => a.id));
      const axis: Axis =
        list === "columns"
          ? { id: "", label: "", query: "", kind: "device" }
          : { id: "", label: "", query: "" };
      if (list === "rows") axis.abstraction = "in vitro";
      const created = { ...axis, id: slugify("", used) };
      return { ...cur, [list]: [...cur[list], created] };
    });
  };

  const removeAxis = (list: "rows" | "columns" | "probes", index: number) => {
    setDraft((cur) => ({ ...cur, [list]: cur[list].filter((_, i) => i !== index) }));
  };

  const setCalibration = (key: keyof NonNullable<MapSpec["calibration"]>, value: string) => {
    setDraft((cur) => {
      const cal = { ...(cur.calibration ?? {}) };
      if (value === "") delete cal[key];
      else cal[key] = Number(value);
      return { ...cur, calibration: cal };
    });
  };

  const harvestDisabled = shownErrors.length > 0 || jobRunning;
  const buildDisabled =
    shownErrors.length > 0 ||
    jobRunning ||
    harvest === null ||
    (harvest !== null && harvest.specChanged);

  // Consensus topic groups from the vocabulary stage, as axis-row candidates.
  const { project } = useProject();
  const topicGroups = readVocabulary(project.vocabulary).topicGroups ?? [];
  const addFromTopicGroup = (groupLabel: string) => {
    const group = topicGroups.find((g) => g.label === groupLabel);
    if (!group) return;
    setDraft((cur) => {
      const used = new Set([...cur.rows, ...cur.columns, ...cur.probes].map((a) => a.id));
      const created: Axis = {
        id: slugify(group.label, used),
        label: group.label,
        query: group.terms.map((t) => `"${t}"`).join(" OR "),
        abstraction: "in vitro",
        from_group: group.label,
      };
      return { ...cur, rows: [...cur.rows, created] };
    });
  };

  return (
    <div className="space-y-4 text-sm">
      {topicGroups.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <label className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
            <span>Add approach from a consensus topic group</span>
            <select
              value=""
              onChange={(e) => {
                if (e.target.value) addFromTopicGroup(e.target.value);
              }}
              aria-label="Add approach from a consensus topic group"
              className={selectClass}
            >
              <option value="">Choose a group</option>
              {topicGroups.map((group) => (
                <option key={group.label} value={group.label}>
                  {group.label} ({group.terms.length} terms)
                </option>
              ))}
            </select>
          </label>
          <span className="text-[var(--muted-foreground)]">
            The group lands as a draft row with an OR over its terms; save to keep it.
          </span>
        </div>
      )}
      <AxisTable
        title="Approaches (rows)"
        list="rows"
        axes={draft.rows}
        withAbstraction
        onChange={setAxis}
        onAdd={addAxis}
        onRemove={removeAxis}
      />
      <AxisTable
        title="Targets (columns)"
        list="columns"
        axes={draft.columns}
        withKind
        onChange={setAxis}
        onAdd={addAxis}
        onRemove={removeAxis}
      />
      <AxisTable
        title="Gap probes"
        list="probes"
        axes={draft.probes}
        withStatement
        onChange={setAxis}
        onAdd={addAxis}
        onRemove={removeAxis}
      />

      <div className="flex flex-wrap items-end gap-3">
        {(
          [
            ["min_expected", "Min expected"],
            ["gap_papers", "Gap papers"],
            ["deficit_ratio", "Deficit ratio"],
            ["surplus_ratio", "Surplus ratio"],
          ] as const
        ).map(([key, label]) => (
          <label key={key} className="flex flex-col gap-1 text-xs">
            <span className="text-[var(--muted-foreground)]">{label}</span>
            <Input
              type="number"
              step="any"
              value={draft.calibration?.[key] ?? ""}
              onChange={(e) => setCalibration(key, e.target.value)}
              className="w-28"
            />
          </label>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={save} disabled={saving}>
          Save specification
        </Button>
        {shownErrors.length === 0 ? (
          <Badge variant="secondary">Specification is valid</Badge>
        ) : (
          <Badge variant="destructive">
            {shownErrors.length} {shownErrors.length === 1 ? "problem" : "problems"}
          </Badge>
        )}
        {message && <span className="text-xs text-[var(--muted-foreground)]">{message}</span>}
      </div>
      {shownErrors.length > 0 && (
        <ul className="list-inside list-disc space-y-0.5 text-xs text-[var(--destructive)]">
          {shownErrors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}

      <div className="rounded-[var(--radius)] border border-[var(--border)] p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" disabled={harvestDisabled} onClick={startHarvest}>
            Harvest counts
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={buildDisabled}
            onClick={startBuild}
            title={
              harvest?.specChanged ? "The specification changed since the last harvest" : undefined
            }
          >
            Build map
          </Button>
          {price && (
            <span className="text-xs text-[var(--muted-foreground)]">
              Harvest price ≈ ${price.usd.toFixed(4)} (
              {Object.entries(price.calls)
                .filter(([, n]) => n > 0)
                .map(([cls, n]) => `${formatInt(n)} ${cls}`)
                .join(", ")}
              )
            </span>
          )}
        </div>
        {harvest && (
          <p className="mt-2 text-xs text-[var(--muted-foreground)]">
            Last harvest: {formatInt(harvest.cells)} cells over {formatInt(harvest.works)} works
            {hasInstitution ? `, ${formatInt(harvest.instDois)} home DOIs` : ""}.
            {harvest.specChanged ? " The specification changed since then; harvest again." : ""}
          </p>
        )}
        {jobRunning && (
          <p className="mt-2 text-xs text-[var(--muted-foreground)]">
            {job?.kind === "map-build" ? "Building" : "Harvesting"}
            {job ? ` — ${jobStage(job) || "running"}` : "…"}
          </p>
        )}
        {job && job.status === "failed" && (
          <p className="mt-2 text-xs text-[var(--destructive)]">
            The job failed: {job.error ?? "unknown error"}
          </p>
        )}
      </div>
    </div>
  );
}

function AxisTable({
  title,
  list,
  axes,
  withAbstraction,
  withKind,
  withStatement,
  onChange,
  onAdd,
  onRemove,
}: {
  title: string;
  list: "rows" | "columns" | "probes";
  axes: Axis[];
  withAbstraction?: boolean;
  withKind?: boolean;
  withStatement?: boolean;
  onChange: (list: "rows" | "columns" | "probes", index: number, patch: Partial<Axis>) => void;
  onAdd: (list: "rows" | "columns" | "probes") => void;
  onRemove: (list: "rows" | "columns" | "probes", index: number) => void;
}) {
  return (
    <div>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-[var(--muted-foreground)]">{title}</h3>
        <Button
          variant="outline"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={() => onAdd(list)}
        >
          Add
        </Button>
      </div>
      <div className="mt-2 space-y-2">
        {axes.map((axis, i) => (
          <div key={`${axis.id}-${i}`} className="flex flex-wrap items-center gap-2">
            <Input
              value={axis.label ?? ""}
              onChange={(e) => onChange(list, i, { label: e.target.value })}
              placeholder="Label"
              aria-label="Label"
              className="w-44"
            />
            <Input
              value={axis.query ?? ""}
              onChange={(e) => onChange(list, i, { query: e.target.value, terms: undefined })}
              placeholder='Query, e.g. reactor OR "heat exchanger"'
              aria-label="Query clause"
              className="min-w-56 flex-1"
            />
            {withAbstraction && (
              <select
                value={axis.abstraction ?? ""}
                onChange={(e) => onChange(list, i, { abstraction: e.target.value })}
                aria-label="Abstraction layer"
                className="h-9 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-xs"
              >
                {ABSTRACTIONS.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            )}
            {withKind && (
              <select
                value={axis.kind ?? "device"}
                onChange={(e) => onChange(list, i, { kind: e.target.value })}
                aria-label="Target kind"
                className="h-9 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-xs"
              >
                {KINDS.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            )}
            {withStatement && (
              <Input
                value={axis.statement ?? ""}
                onChange={(e) => onChange(list, i, { statement: e.target.value })}
                placeholder="Gap statement (optional)"
                aria-label="Gap statement"
                className="w-56"
              />
            )}
            <span className="min-w-16 text-xs text-[var(--muted-foreground)]">{axis.id}</span>
            <Button
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-xs text-[var(--muted-foreground)]"
              onClick={() => onRemove(list, i)}
              aria-label={`Remove ${axis.label || axis.id || "row"}`}
            >
              Remove
            </Button>
          </div>
        ))}
        {axes.length === 0 && (
          <p className="text-xs text-[var(--muted-foreground)]">None defined.</p>
        )}
      </div>
    </div>
  );
}
