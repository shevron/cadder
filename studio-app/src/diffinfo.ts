// What the Changes tab says in words about a diff: its summary, the legend, and the details of a part or an
// assembly (changes.ts).

import { html, nothing, type TemplateResult } from "lit";
import {
  type AssemblyDiff,
  type DiffData,
  type InstanceDiff,
  type PartDiff,
  revisionName,
  shortRevisionName,
} from "./diff";
import type { DiffMode } from "./diffviewer";
import { changeBadge } from "./ui";

const INSTANCE_ORDER: Record<InstanceDiff["status"], number> = {
  modified: 0,
  moved: 1,
  added: 2,
  removed: 3,
  unchanged: 4,
};

function fixed(x: number | null | undefined, digits = 2): string {
  return x === null || x === undefined ? "–" : x.toFixed(digits);
}

function signed(x: number | null | undefined, digits = 2): string {
  return (x ?? -1) >= 0 ? `+${fixed(x, digits)}` : fixed(x, digits);
}

// ---- the summary

/** What changed in all: how many parts and assemblies, and the commits and source files. */
export function renderSummary(data: DiffData, embedded: boolean): TemplateResult {
  const { files, log, params } = data.source;
  return html`
    ${embedded ? html`<div class="revs"><code>${revisionName(data.a)}</code> → <code>${revisionName(data.b)}</code></div>` : nothing}
    <div>${statusCounts(data.parts, "part")}${statusCounts(data.assemblies, "assembly")}</div>
    <details>
      <summary>Commits and source changes (${log.length} commits, ${files.length} files)</summary>
      ${log.length ? sourceList(`${log.length} commit(s)`, log) : nothing}
      ${
        files.length
          ? sourceList(
              `${files.length} source file(s) changed`,
              files.map((f) => `+${f.added} −${f.deleted} ${f.path}`),
            )
          : nothing
      }
      ${params ? renderDiffText("params", params) : nothing}
      ${!log.length && !files.length && !params ? html`<div class="muted">No source changes.</div>` : nothing}
    </details>
  `;
}

/** A badge per kind of change: "2 part modified". */
function statusCounts(items: { status: string }[], what: string): TemplateResult[] {
  const counts = new Map<string, number>();
  for (const { status } of items) {
    counts.set(status, (counts.get(status) ?? 0) + 1);
  }
  counts.delete("unchanged");
  return [...counts].map(([status, n]) => html`${changeBadge(status, `${n} ${what} ${status}`)} `);
}

function sourceList(title: string, lines: string[]): TemplateResult {
  return html`<div class="muted">${title}</div>
    <ul class="mono">
      ${lines.map((line) => html`<li>${line}</li>`)}
    </ul>`;
}

// ---- the legend

interface Chip {
  kind: string; // the swatch
  text: string; // one or two words
  tip: string; // the longer meaning, in a tooltip
}

/** What the colors of the 3D view mean, in the mode shown. */
export function renderLegend(mode: DiffMode, data: DiffData, part: PartDiff | undefined): TemplateResult {
  if (mode === "overlay") {
    return legend(overlayChips(data).map(renderChip));
  }
  if (mode === "changes") {
    return legend((part ? partChips(part) : ASSEMBLY_CHIPS).map(renderChip));
  }
  return legend([html`<span class="chip">${mode === "swipe" ? "before | after" : mode}</span>`]);
}

function legend(chips: TemplateResult[]): TemplateResult {
  return html`<div class="legend">${chips}</div>`;
}

function renderChip({ kind, text, tip }: Chip, index: number): TemplateResult {
  const id = `legend-${index + 1}`;
  return html`<span id=${id} class="chip"><i class="sw-${kind}"></i>${text}</span
    ><wa-tooltip for=${id} placement="bottom">${tip}</wa-tooltip>`;
}

function overlayChips({ a, b }: DiffData): Chip[] {
  return [
    {
      kind: "removed",
      text: `before · ${shortRevisionName(a)}`,
      tip: `What exists only in ${revisionName(a)}, drawn see-through`,
    },
    {
      kind: "added",
      text: `after · ${shortRevisionName(b)}`,
      tip: `What exists only in ${revisionName(b)}, drawn see-through`,
    },
  ];
}

function partChips(part: PartDiff): Chip[] {
  return [
    { kind: "added", text: "added", tip: `Material that is new${volumeText(part.addedVolume)}` },
    { kind: "removed", text: "removed", tip: `Material that is gone${volumeText(part.removedVolume)}` },
  ];
}

const ASSEMBLY_CHIPS: Chip[] = [
  { kind: "added", text: "added", tip: "Material that is new" },
  { kind: "removed", text: "removed", tip: "Material that is gone, or the old position of a part that moved" },
  { kind: "modified", text: "modified", tip: "A part that moved or changed shape" },
  { kind: "unchanged", text: "unchanged", tip: "Parts that did not change, drawn faint" },
];

function volumeText(x: number | null | undefined): string {
  return x === null || x === undefined ? "" : ` (${fixed(x, 1)} mm³)`;
}

// ---- the details

/** A row of a part's measurements; what is left out is empty. */
interface Measure {
  label: string;
  before?: string;
  after?: string;
  delta?: string;
  unit?: string;
}

function measureRow({ label, before = "", after = "", delta = "", unit = "" }: Measure): TemplateResult {
  return html`<tr>
    <th>${label}</th>
    <td class="num">${before}</td>
    <td class="num">${after}</td>
    <td class="num">${delta}</td>
    <td>${unit}</td>
  </tr>`;
}

export function renderPartDetails(
  part: PartDiff,
  source: DiffData["source"]["parts"][string] | undefined,
): TemplateResult {
  return html`
    <div>
      <strong>${part.name}</strong> ${changeBadge(part.status)}
      ${part.note ? html`<span class="muted">${part.note}</span>` : nothing}
    </div>
    <table class="ui-table">
      <tr>
        <th></th>
        <th class="num">before</th>
        <th class="num">after</th>
        <th class="num">Δ</th>
        <th></th>
      </tr>
      ${measuresOf(part).map(measureRow)}
    </table>
    ${source?.fem ? html`<div class="fem">FEM: ${source.fem}</div>` : nothing}
    ${source ? renderDiffText(source.path || "source", source.diff ?? "") : nothing}
  `;
}

function measuresOf(part: PartDiff): Measure[] {
  const { before: a, after: b, addedVolume, removedVolume, shift } = part;
  return [
    {
      label: "Volume",
      before: fixed(a?.volume, 1),
      after: fixed(b?.volume, 1),
      delta: signed(part.volume_delta, 1),
      unit: "mm³",
    },
    ...([0, 1, 2] as const).map((k) => sizeMeasure(part, k)),
    ...(addedVolume === null
      ? []
      : [
          { label: "Added material", delta: signed(addedVolume, 1), unit: "mm³" },
          { label: "Removed material", delta: signed(-(removedVolume ?? 0), 1), unit: "mm³" },
        ]),
    ...(shift ? [{ label: "Origin shift", delta: shift.map((x) => signed(x)).join("  "), unit: "mm (x y z)" }] : []),
    { label: "Triangles", before: String(a?.triangles ?? "–"), after: String(b?.triangles ?? "–") },
  ];
}

function sizeMeasure(part: PartDiff, k: 0 | 1 | 2): Measure {
  const [before, after] = [part.before, part.after].map((s) => fixed(s && s.bbox_max[k] - s.bbox_min[k]));
  return { label: `Size ${"XYZ"[k]}`, before, after, delta: signed(part.size_delta?.[k]), unit: "mm" };
}

/** An assembly's changed instances; picking one calls back with its index. */
export function renderAssemblyDetails(
  assembly: AssemblyDiff,
  focused: number | null,
  onPick: (id: number) => void,
): TemplateResult {
  const { counts } = assembly;
  const summary = ["modified", "moved", "added", "removed"]
    .filter((k) => counts[k])
    .map((k) => `${counts[k]} ${k}`)
    .join(", ");
  const changed = assembly.instances
    .map((instance, id) => ({ instance, id }))
    .filter(({ instance }) => instance.status !== "unchanged")
    .sort((x, y) => compareInstances(x.instance, y.instance));
  return html`
    <div>
      <strong>${assembly.name}</strong> ${changeBadge(assembly.status)}
      <span class="muted">${summary || assembly.note}</span>
    </div>
    ${
      changed.length
        ? html`<table class="instances ui-table">
              <tr>
                <th>Status</th>
                <th>Instance</th>
                <th>Change</th>
              </tr>
              ${changed.map(({ instance, id }) => instanceRow(instance, focused === id, () => onPick(id)))}
            </table>
            <div class="muted">Click an instance (here or in 3D) to show only its change; again to show all.</div>`
        : nothing
    }
  `;
}

function compareInstances(x: InstanceDiff, y: InstanceDiff): number {
  return (
    INSTANCE_ORDER[x.status] - INSTANCE_ORDER[y.status] ||
    Number(y.printed) - Number(x.printed) ||
    x.label.localeCompare(y.label)
  );
}

function instanceRow(instance: InstanceDiff, on: boolean, onClick: () => void): TemplateResult {
  return html`<tr class=${on ? "sel" : ""} @click=${onClick}>
    <td>${changeBadge(instance.status)}</td>
    <td>${instance.label}${instance.printed ? "" : html` <span class="muted">(hardware)</span>`}</td>
    <td>${changeText(instance)}</td>
  </tr>`;
}

/** What changed about an instance: how far it moved, and the material it gained and lost. */
function changeText(i: InstanceDiff): string {
  const parts: string[] = [];
  if (i.shift?.some((x) => Math.abs(x) > 1e-3)) {
    parts.push(`moved ${i.shift.map((x) => signed(x)).join(" ")} mm${i.rotated ? " (turned)" : ""}`);
  }
  if (i.addedVolume !== null) {
    parts.push(`+${fixed(i.addedVolume, 1)} / −${fixed(i.removedVolume, 1)} mm³`);
  }
  return parts.join("; ");
}

// ---- source diffs

/** What a line of a unified diff is, as its class: added, deleted, a hunk's head or context. */
function lineKind(line: string): string {
  if (line.startsWith("+")) {
    return "add";
  }
  if (line.startsWith("-")) {
    return "del";
  }
  return line.startsWith("@@") ? "hunk" : "";
}

/** A unified diff, colored; no text: the cause is elsewhere. */
function renderDiffText(title: string, text: string): TemplateResult {
  if (!text) {
    return html`<details class="src">
      <summary>Source: ${title} (no textual change: the cause is elsewhere, e.g. the parameters)</summary>
    </details>`;
  }
  return html`
    <details class="src">
      <summary>Source diff: ${title}</summary>
      <pre class="diff">
${text.split("\n").map((line) => {
          return html`<span class=${lineKind(line)}>${`${line}\n`}</span>`; // in the expression: Prettier would make it a space
        })}</pre>
    </details>
  `;
}
