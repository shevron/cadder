// The right panel: what the selection is.

import { html, nothing, type TemplateResult } from "lit";
import {
  assemblyDownloadUrl,
  partDownloadUrl,
  type AssemblyInfo,
  type AssemblyNode,
  type BomData,
  type DownloadFormat,
  type ConnectionData,
  type HandleData,
  type NodeData,
  type PartInfo,
  type PartKind,
  type PartNode,
  type SceneData,
  type Vector,
} from "./api";
import { renderFem } from "./fem";
import { renderPlates } from "./plates";
import { label } from "./labels";
import { partNodes } from "./scene";
import type { Store } from "./store";
import { badge, button, downloadMenu, message } from "./ui";

function mm(value: number): string {
  return value.toFixed(Math.abs(value) >= 100 ? 1 : 2).replace(/\.?0+$/, "");
}

/** A mass as shown: in grams, above 1000 g in kilograms. */
function mass(grams: number): string {
  return grams > 1000 ? `${Number((grams / 1000).toFixed(3))} kg` : `${grams} g`;
}

function size([low, high]: [Vector, Vector]): string {
  return `${([0, 1, 2] as const).map((i) => mm(high[i] - low[i])).join(" × ")} mm`;
}

// fields the part panel shows on rows of their own
const SHOWN = new Set(["material", "profile", "build_direction"]);

function row(name: string, value: unknown): TemplateResult | typeof nothing {
  if (value === undefined || value === null || value === "") {
    return nothing;
  }
  return html`<tr>
    <th>${label(name)}</th>
    <td>${value}</td>
  </tr>`;
}

export interface Info {
  body: TemplateResult; // scrolls
  actions: TemplateResult | typeof nothing; // pinned under it: at most two buttons
}

/** What the server measured of the assembly at `path` in the assembly `name`, or why it could not. */
export interface AssemblyDetails {
  name: string;
  path: string;
  result: AssemblyInfo | { error: string };
}

/** The information about the selected node (or the part shown). */
export function renderInfo(store: Store, part: PartInfo | null, details: AssemblyDetails | null): Info {
  const scene = store.scene;
  if (!scene) {
    return { body: html`<p class="muted pad">Nothing shown.</p>`, actions: nothing };
  }
  const node = store.selectedNode();
  if (!node) {
    return { body: html`<p class="muted pad">${store.selection} isn't in this assembly.</p>`, actions: nothing };
  }
  if (node.kind === "assembly") {
    return renderAssembly(store, scene, node, details);
  }
  return renderPart(store, scene, node, part);
}

/** The row that waits for what the server measures. */
const WAITING = html`<tr>
  <td colspan="2"><wa-spinner></wa-spinner></td>
</tr>`;

function renderAssembly(store: Store, scene: SceneData, node: AssemblyNode, details: AssemblyDetails | null): Info {
  const parts = partNodes(node);
  const problems = node.path === "" ? scene.problems : scene.problems.filter((p) => p.startsWith(node.path + "/"));
  const body = html`
    <h2>${node.path === "" ? scene.name : node.name}</h2>
    <p class="class">${badge("Assembly", "accent", node.class)}${parentCaption(scene, node)}</p>
    <p>${node.path === "" ? scene.description : node.description}</p>
    <table class="props">
      ${row("path", node.path || "(root)")}${row("parts", parts.length)}
      ${details ? renderMeasured(details.result) : WAITING}
    </table>
    ${renderProblems(problems)}
    <h3>Bill of materials</h3>
    ${renderBom(store, scene.boms[node.path])}
    ${node.path === "" && store.view.type === "assembly" && hasPrintedParts(scene) ? renderPlates(store) : nothing}
  `;
  const name = store.view.type === "assembly" ? store.view.name : "";
  const actions =
    store.view.type === "assembly"
      ? renderDownloads(store, node.downloads, (key) => assemblyDownloadUrl(name, key, store.values, node.path))
      : nothing;
  return { body, actions };
}

function renderProblems(problems: string[]): TemplateResult {
  if (!problems.length) {
    return message("success", "Checks pass.");
  }
  return message(
    "danger",
    html`<strong>Problems</strong>`,
    html`<ul>
      ${problems.map((p) => html`<li>${p}</li>`)}
    </ul>`,
  );
}

function renderBom(store: Store, bom: BomData | undefined): TemplateResult | typeof nothing {
  if (!bom) {
    return nothing;
  }
  return html`<table class="bom ui-table">
    <tr>
      <th scope="col" class="num">Qty</th>
      <th scope="col">Part</th>
    </tr>
    ${bom.lines.map((line) => renderBomLine(store, line))}
    <tr class="total">
      <td class="num">${bom.total}</td>
      <td class="muted">in all, sub-assemblies included</td>
    </tr>
  </table>`;
}

/** A line of the bill of materials: marks its parts in the 3D view, and shows the part when picked. */
function renderBomLine(store: Store, line: BomData["lines"][number]): TemplateResult {
  return html`<tr
    class="clickable ${line.kind}"
    tabindex="0"
    @mouseenter=${() => store.highlightPart(line.id)}
    @mouseleave=${() => store.highlightPart(null)}
    @focus=${() => store.highlightPart(line.id)}
    @blur=${() => store.highlightPart(null)}
    @click=${() => store.show({ type: "part", id: line.id })}
    @keydown=${(e: KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        store.show({ type: "part", id: line.id });
      }
    }}
    title="Show this part on its own (Enter)"
  >
    <td class="num">${line.qty}</td>
    <td title=${line.description}>${line.name} <span class="muted">${line.ipn}</span></td>
  </tr>`;
}

/** Whether there is anything to lay out on print plates. */
function hasPrintedParts(scene: SceneData): boolean {
  return Object.values(scene.parts).some((part) => part.kind === "printed");
}

/** The rows with an assembly's size, materials and mass; parts of unknown density are not in the mass. */
function renderMeasured(result: AssemblyDetails["result"]): TemplateResult {
  if ("error" in result) {
    return html`<tr>
      <td colspan="2">
        ${message("danger", "The size and mass could not be computed.", html`<pre>${result.error}</pre>`)}
      </td>
    </tr>`;
  }
  const { bbox, mass_g, unweighed, materials } = result;
  const missing = unweighed
    ? html`<br /><span class="muted"
          >without ${unweighed} ${unweighed === 1 ? "part" : "parts"} of unknown density</span
        >`
    : nothing;
  const unknown = unweighed ? "Unknown: no part has a known density" : undefined;
  return html`
    ${row("size", bbox && size(bbox))} ${row("materials", materials.join(", "))}
    ${row("mass", mass_g === null ? unknown : html`${mass(mass_g)} (solid)${missing}`)}
  `;
}

function renderPart(store: Store, scene: SceneData, node: PartNode, part: PartInfo | null): Info {
  const quantity = partNodes(scene.root).filter((n) => n.part === node.part).length;
  const connections = scene.connections.filter((c) => c.own.path === node.path || c.target.path === node.path);
  const info = scene.parts[node.part];
  const body = html`
    <h2>${node.name}</h2>
    <p class="class">${kindBadge(info?.kind, info?.class ?? node.class)}${parentCaption(scene, node)}</p>
    <p>${info?.description}</p>
    <table class="props">
      ${row("path", node.path)} ${quantity > 1 ? row("quantity", `${quantity} ×`) : nothing}
      ${part ? renderPartRows(part) : WAITING}
    </table>
    ${part?.material !== undefined ? renderFem(store, node.part) : nothing} ${renderConnections(node, connections)}
    ${renderHandles(part?.handles ?? [])}
  `;
  return { body, actions: partActions(store, node.part, info?.downloads) };
}

function partActions(store: Store, id: string, formats: DownloadFormat[] | undefined): TemplateResult {
  return html`${
    store.view.type === "assembly"
      ? button("Show on its own", { small: true, onClick: () => store.show({ type: "part", id }) })
      : nothing
  }
  ${renderDownloads(store, formats, (key) => partDownloadUrl(id, key))}`;
}

/** The rows with a part's own properties. */
function renderPartRows(part: PartInfo): TemplateResult {
  return html`
    ${row("size", size(part.bbox))} ${row("volume", `${mm(part.volume_mm3 / 1000)} cm³`)}
    ${row("material", part.material)}
    ${row("mass", part.mass_g !== undefined ? `${mass(part.mass_g)} (solid)` : undefined)}
    ${row("profile", part.profile)} ${row("build_direction", part.build_direction?.join(", "))}
    ${Object.entries(part.fields)
      .filter(([k]) => !SHOWN.has(k))
      .map(([k, v]) => row(k, Array.isArray(v) ? v.join(" × ") : String(v)))}
    ${row("source", sourceText(part.source))}
  `;
}

/** Where a part is defined: its file and line, else its module. */
function sourceText(source: PartInfo["source"]): string | null | undefined {
  if (!source?.file) {
    return source?.module;
  }
  return source.line ? `${source.file}:${source.line}` : source.file;
}

function renderHandles(handles: HandleData[]): TemplateResult | typeof nothing {
  if (!handles.length) {
    return nothing;
  }
  return html`<h3>Handles</h3>
    <table class="handles ui-table">
      <tr>
        <th>Name</th>
        <th>Kind</th>
        <th>Size</th>
        <th>At (mm)</th>
      </tr>
      ${handles.map(renderHandle)}
    </table>`;
}

function renderHandle(handle: HandleData): TemplateResult {
  const at = handle.matrix.slice(0, 3).map((axis) => mm(axis[3]));
  return html`<tr>
    <td>${handle.name}</td>
    <td>${handle.kind}</td>
    <td>${handle.size ?? ""}</td>
    <td class="num">${at.join(", ")}</td>
  </tr>`;
}

/** The Download menu: the formats the server offers for this part or assembly (nothing without any). */
function renderDownloads(
  store: Store,
  formats: DownloadFormat[] | undefined,
  url: (key: string) => string,
): TemplateResult | typeof nothing {
  if (!formats?.length) {
    return nothing;
  }
  const items = formats.map((format) => ({ label: format.label, hint: format.hint, url: url(format.key) }));
  return downloadMenu(
    items,
    items.some((item) => store.downloading.has(item.url)),
    (chosen) => void store.download(chosen),
  );
}

function renderConnections(node: NodeData, connections: ConnectionData[]): TemplateResult | typeof nothing {
  if (!connections.length) {
    return nothing;
  }
  return html`
    <h3>Connections</h3>
    <table class="connections ui-table">
      ${connections.map((c) => renderConnection(node, c))}
    </table>
  `;
}

/** A connection as seen from `node`: its handle, the other one and the joint. */
function renderConnection(node: NodeData, c: ConnectionData): TemplateResult {
  const own = c.own.path === node.path;
  const mine = own ? c.own : c.target;
  const other = own ? c.target : c.own;
  return html`<tr>
    <td>${mine.handle}</td>
    <td>${own ? "→" : "←"}</td>
    <td>${other.path.split("/").pop()}.${other.handle}</td>
    <td class="joint ${c.joint.type}">${c.check ? "check" : c.joint.type}${motionText(c.joint)}</td>
  </tr>`;
}

/** How far a joint is moved and its limits, after its type ("": it can't move). */
function motionText(joint: ConnectionData["joint"]): string {
  if (joint.type === "Fixed") {
    return "";
  }
  const unit = joint.type === "Slider" ? "mm" : "°";
  return ` ${mm(joint.value ?? 0)} ${unit}${joint.limits ? ` (${joint.limits.join("…")})` : ""}`;
}

/** "in slide": the assembly the node sits in (the kind is the badge before it, never repeated here). */
function parentCaption(scene: SceneData, node: NodeData): TemplateResult | typeof nothing {
  if (node.path === "") {
    return nothing;
  }
  const segments = node.path.split("/");
  const parent = segments.length > 1 ? segments[segments.length - 2] : scene.name;
  return html` <span class="caption muted">in ${parent}</span>`;
}

const KIND_LABELS: Record<PartKind, string> = {
  printed: "Printed part",
  cut: "Cut part",
  sheet: "Sheet part",
  purchased: "Purchased part",
  reference: "Reference",
};

function kindBadge(kind: PartKind | undefined, className: string): TemplateResult {
  return badge(kind ? KIND_LABELS[kind] : "Part", kind === "printed" ? "printed" : "neutral", className);
}
