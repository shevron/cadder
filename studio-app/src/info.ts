// The right panel: what the selection is (RFC §5.3).

import { html, nothing, type TemplateResult } from "lit";
import { stlUrl, type ConnectionData, type NodeData, type PartInfo, type PartLabel, type SceneData } from "./api";
import { renderFem } from "./fem";
import { renderPlates } from "./plates";
import { walk, type Store } from "./store";

const mm = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(2)).replace(/\.?0+$/, "");

// fields the part panel shows on rows of their own
const SHOWN = new Set(["material", "profile", "build_direction"]);

function row(name: string, value: unknown): TemplateResult | typeof nothing {
  if (value === undefined || value === null || value === "") return nothing;
  return html`<tr><th>${name}</th><td>${value}</td></tr>`;
}

/** The information about the selected node (or the part shown). */
export function renderInfo(store: Store, part: PartInfo | null): TemplateResult {
  const scene = store.scene;
  if (!scene) return html`<p class="muted">Nothing shown.</p>`;
  const node = store.selectedNode();
  if (!node) return html`<p class="muted">${store.selection} isn't in this assembly.</p>`;
  if (node.kind === "assembly") return renderAssembly(store, scene, node);
  return renderPart(store, scene, node, part);
}

function renderAssembly(store: Store, scene: SceneData, node: NodeData): TemplateResult {
  const parts = [...walk(node)].filter((n) => n.kind === "part");
  const counts = new Map<string, number>();
  for (const n of parts) counts.set(n.part!, (counts.get(n.part!) ?? 0) + 1);
  const bom = [...counts.entries()]
    .map(([id, count]) => ({ id, count, label: scene.parts[id] }))
    .map((line) => ({ ...line, detail: detail(line.label, scene) }))
    .sort((a, b) => a.label.name.localeCompare(b.label.name) || a.detail.localeCompare(b.detail));
  const problems = node.path === "" ? scene.problems : scene.problems.filter((p) => p.startsWith(node.path + "/"));
  return html`
    <h2>${node.path === "" ? scene.name : node.name}</h2>
    <p class="class">${node.class}${node.path ? html` · ${node.component}` : nothing}</p>
    <p>${node.path === "" ? scene.description : node.description}</p>
    <table class="props">${row("path", node.path || "(root)")}${row("parts", parts.length)}</table>
    ${problems.length
      ? html`<wa-callout variant="danger"><strong>Problems</strong>
          <ul>${problems.map((p) => html`<li>${p}</li>`)}</ul></wa-callout>`
      : html`<p class="ok">Checks pass.</p>`}
    <h3>Bill of materials</h3>
    <table class="bom">
      <tr><th>Qty</th><th>Part</th></tr>
      ${bom.map(
        (line) => html`<tr
          class="clickable ${line.label.kind}"
          @mouseenter=${() => store.highlightPart(line.id)}
          @mouseleave=${() => store.highlightPart(null)}
          @click=${() => store.show({ type: "part", id: line.id })}
          title="Show this part on its own"
        >
          <td>${line.count}</td><td>${line.label.name}${line.detail ? html` <span class="muted">${line.detail}</span>` : nothing}</td>
        </tr>`,
      )}
    </table>
    ${node.path === "" && store.view.type === "assembly" ? renderPlates(store) : nothing}
  `;
}

/** What tells a part from the scene's other parts of the same name: the fields that differ
 * ("length 312"), or "" when the name is unique. */
function detail(label: PartLabel, scene: SceneData): string {
  const same = Object.values(scene.parts).filter((other) => other.name === label.name);
  if (same.length < 2) return "";
  const text = (value: unknown) => (Array.isArray(value) ? value.join(" × ") : String(value));
  return Object.entries(label.fields)
    .filter(([key, value]) => same.some((other) => text(other.fields[key]) !== text(value)))
    .map(([key, value]) => `${key} ${typeof value === "number" ? mm(value) : text(value)}`)
    .join(", ");
}

function renderPart(store: Store, scene: SceneData, node: NodeData, part: PartInfo | null): TemplateResult {
  const quantity = [...walk(scene.root)].filter((n) => n.part === node.part).length;
  const connections = scene.connections.filter((c) => c.own.path === node.path || c.target.path === node.path);
  const label = scene.parts[node.part!];
  const size = part ? part.bbox[1].map((high, i) => high - part.bbox[0][i]) : null;
  return html`
    <h2>${node.name}</h2>
    <p class="class">${label?.class ?? node.class}${node.name !== node.component ? html` · ${node.component}` : nothing}</p>
    <p>${label?.description}</p>
    <table class="props">
      ${row("path", node.path || nothing)}
      ${quantity > 1 ? row("in this assembly", `${quantity} ×`) : nothing}
      ${part
        ? html`
            ${row("size", size && `${size.map(mm).join(" × ")} mm`)}
            ${row("volume", `${mm(part.volume_mm3 / 1000)} cm³`)}
            ${row("material", part.material)}
            ${row("mass", part.mass_g !== undefined ? `${part.mass_g} g (solid)` : undefined)}
            ${row("print profile", part.profile)}
            ${row("build direction", part.build_direction?.join(", "))}
            ${Object.entries(part.fields).filter(([k]) => !SHOWN.has(k)).map(([k, v]) => row(k, Array.isArray(v) ? v.join(" × ") : String(v)))}
            ${row(
              "source",
              part.source?.file ? `${part.source.file}${part.source.line ? `:${part.source.line}` : ""}` : part.source?.module,
            )}
          `
        : html`<tr><td colspan="2"><wa-spinner></wa-spinner></td></tr>`}
    </table>
    <p class="actions">
      ${store.view.type === "assembly"
        ? html`<wa-button size="s" @click=${() => store.show({ type: "part", id: node.part! })}>Show on its own</wa-button>`
        : nothing}
      <a href=${stlUrl(node.part!)} download title="Its geometry as printed (print pose)">Download STL</a>
    </p>
    ${part?.material !== undefined ? renderFem(store, node.part!) : nothing}
    ${connections.length ? renderConnections(node, connections) : nothing}
    ${part && part.handles.length
      ? html`<h3>Handles</h3>
          <table class="handles">
            <tr><th>Name</th><th>Kind</th><th>Size</th><th>At</th></tr>
            ${part.handles.map(
              (h) => html`<tr>
                <td>${h.name}</td><td>${h.kind}</td><td>${h.size ?? ""}</td>
                <td class="num">${[0, 1, 2].map((i) => mm(h.matrix[i][3])).join(", ")}</td>
              </tr>`,
            )}
          </table>`
      : nothing}
  `;
}

function renderConnections(node: NodeData, connections: ConnectionData[]): TemplateResult {
  return html`
    <h3>Connections</h3>
    <table class="connections">
      ${connections.map((c) => {
        const own = c.own.path === node.path;
        const mine = own ? c.own : c.target;
        const other = own ? c.target : c.own;
        const j = c.joint;
        const motion =
          j.type === "Fixed" ? "" : ` ${mm(j.value ?? 0)} ${j.type === "Slider" ? "mm" : "°"}${j.limits ? ` (${j.limits.join("…")})` : ""}`;
        return html`<tr>
          <td>${mine.handle}</td>
          <td>${own ? "→" : "←"}</td>
          <td>${other.path.split("/").pop()}.${other.handle}</td>
          <td class="joint ${j.type}">${c.check ? "check" : j.type}${motion}</td>
        </tr>`;
      })}
    </table>
  `;
}
