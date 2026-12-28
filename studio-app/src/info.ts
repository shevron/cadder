// The right panel: what the selection is.

import { html, nothing, type TemplateResult } from "lit";
import {
  assemblyDownloadUrl,
  partDownloadUrl,
  type AssemblyInfo,
  type DownloadFormat,
  type ConnectionData,
  type NodeData,
  type PartInfo,
  type SceneData,
} from "./api";
import { renderFem } from "./fem";
import { renderPlates } from "./plates";
import { label } from "./labels";
import { walk, type Store } from "./store";
import { badge, button, type DownloadItem, downloadMenu, message } from "./ui";

const mm = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(2)).replace(/\.?0+$/, "");

/** A mass as shown: in grams, above 1000 g in kilograms. */
const mass = (grams: number) => (grams > 1000 ? `${Number((grams / 1000).toFixed(3))} kg` : `${grams} g`);

const size = ([low, high]: [number[], number[]]) => `${high.map((value, i) => mm(value - low[i])).join(" × ")} mm`;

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

/** The information about the selected node (or the part shown); `picture` is the Download menu's item for the view. */
export function renderInfo(
  store: Store,
  part: PartInfo | null,
  details: AssemblyDetails | null,
  picture: DownloadItem | null,
): Info {
  const scene = store.scene;
  if (!scene) {
    return { body: html`<p class="muted pad">Nothing shown.</p>`, actions: nothing };
  }
  const node = store.selectedNode();
  if (!node) {
    return { body: html`<p class="muted pad">${store.selection} isn't in this assembly.</p>`, actions: nothing };
  }
  if (node.kind === "assembly") {
    return renderAssembly(store, scene, node, details, picture);
  }
  return renderPart(store, scene, node, part, picture);
}

function renderAssembly(
  store: Store,
  scene: SceneData,
  node: NodeData,
  details: AssemblyDetails | null,
  picture: DownloadItem | null,
): Info {
  const parts = [...walk(node)].filter((n) => n.kind === "part");
  const bom = scene.boms[node.path];
  const problems = node.path === "" ? scene.problems : scene.problems.filter((p) => p.startsWith(node.path + "/"));
  const body = html`
    <h2>${node.path === "" ? scene.name : node.name}</h2>
    <p class="class">${badge("Assembly", "accent", node.class)}${parentCaption(scene, node)}</p>
    <p>${node.path === "" ? scene.description : node.description}</p>
    <table class="props">
      ${row("path", node.path || "(root)")}${row("parts", parts.length)}
      ${
        details
          ? renderMeasured(details.result)
          : html`<tr>
              <td colspan="2"><wa-spinner></wa-spinner></td>
            </tr>`
      }
    </table>
    ${
      problems.length
        ? message(
            "danger",
            html`<strong>Problems</strong>`,
            html`<ul>
              ${problems.map((p) => html`<li>${p}</li>`)}
            </ul>`,
          )
        : message("success", "Checks pass.")
    }
    <h3>Bill of materials</h3>
    <table class="bom ui-table">
      <tr>
        <th scope="col" class="num">Qty</th>
        <th scope="col">Part</th>
      </tr>
      ${bom.lines.map(
        (line) =>
          html`<tr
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
          </tr>`,
      )}
      <tr class="total">
        <td class="num">${bom.total}</td>
        <td class="muted">in all, sub-assemblies included</td>
      </tr>
    </table>
    ${node.path === "" && store.view.type === "assembly" && hasPrintedParts(scene) ? renderPlates(store) : nothing}
  `;
  const name = store.view.type === "assembly" ? store.view.name : "";
  const actions =
    store.view.type === "assembly"
      ? renderDownloads(
          store,
          node.downloads,
          (key) => assemblyDownloadUrl(name, key, store.values, node.path),
          picture,
        )
      : nothing;
  return { body, actions };
}

/** Whether there is anything to lay out on print plates. */
const hasPrintedParts = (scene: SceneData): boolean =>
  Object.values(scene.parts).some((part) => part.kind === "printed");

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

function renderPart(
  store: Store,
  scene: SceneData,
  node: NodeData,
  part: PartInfo | null,
  picture: DownloadItem | null,
): Info {
  const quantity = [...walk(scene.root)].filter((n) => n.part === node.part).length;
  const connections = scene.connections.filter((c) => c.own.path === node.path || c.target.path === node.path);
  const info = scene.parts[node.part!];
  const body = html`
    <h2>${node.name}</h2>
    <p class="class">
      ${badge(kindLabel(info?.kind), info?.kind === "printed" ? "printed" : "neutral", info?.class ?? node.class)}${parentCaption(scene, node)}
    </p>
    <p>${info?.description}</p>
    <table class="props">
      ${row("path", node.path || undefined)} ${quantity > 1 ? row("quantity", `${quantity} ×`) : nothing}
      ${
        part
          ? html`
              ${row("size", size(part.bbox))} ${row("volume", `${mm(part.volume_mm3 / 1000)} cm³`)}
              ${row("material", part.material)}
              ${row("mass", part.mass_g !== undefined ? `${mass(part.mass_g)} (solid)` : undefined)}
              ${row("profile", part.profile)} ${row("build_direction", part.build_direction?.join(", "))}
              ${Object.entries(part.fields)
                .filter(([k]) => !SHOWN.has(k))
                .map(([k, v]) => row(k, Array.isArray(v) ? v.join(" × ") : String(v)))}
              ${row(
                "source",
                part.source?.file
                  ? `${part.source.file}${part.source.line ? `:${part.source.line}` : ""}`
                  : part.source?.module,
              )}
            `
          : html`<tr>
              <td colspan="2"><wa-spinner></wa-spinner></td>
            </tr>`
      }
    </table>
    ${part?.material !== undefined ? renderFem(store, node.part!) : nothing}
    ${connections.length ? renderConnections(node, connections) : nothing}
    ${
      part && part.handles.length
        ? html`<h3>Handles</h3>
            <table class="handles ui-table">
              <tr>
                <th>Name</th>
                <th>Kind</th>
                <th>Size</th>
                <th>At (mm)</th>
              </tr>
              ${part.handles.map(
                (h) =>
                  html`<tr>
                    <td>${h.name}</td>
                    <td>${h.kind}</td>
                    <td>${h.size ?? ""}</td>
                    <td class="num">${[0, 1, 2].map((i) => mm(h.matrix[i][3])).join(", ")}</td>
                  </tr>`,
              )}
            </table>`
        : nothing
    }
  `;
  const actions = html`${
    store.view.type === "assembly"
      ? button("Show on its own", { small: true, onClick: () => store.show({ type: "part", id: node.part! }) })
      : nothing
  }
  ${renderDownloads(store, info?.downloads, (key) => partDownloadUrl(node.part!, key), picture)}`;
  return { body, actions };
}

/** The Download menu: the formats the server offers for this part or assembly (nothing without any). */
function renderDownloads(
  store: Store,
  formats: DownloadFormat[] | undefined,
  url: (key: string) => string,
  picture: DownloadItem | null,
): TemplateResult | typeof nothing {
  if (!formats?.length) {
    return nothing;
  }
  const items: DownloadItem[] = formats.map(({ key, label: name, hint }) => ({ label: name, hint, url: url(key) }));
  if (picture) {
    items.push(picture);
  }
  return downloadMenu(
    items,
    items.some((item) => store.downloading.has(item.url)),
    (chosen) => void store.download(chosen.url, chosen.body?.()),
  );
}

function renderConnections(node: NodeData, connections: ConnectionData[]): TemplateResult {
  return html`
    <h3>Connections</h3>
    <table class="connections ui-table">
      ${connections.map((c) => {
        const own = c.own.path === node.path;
        const mine = own ? c.own : c.target;
        const other = own ? c.target : c.own;
        const j = c.joint;
        const motion =
          j.type === "Fixed"
            ? ""
            : ` ${mm(j.value ?? 0)} ${j.type === "Slider" ? "mm" : "°"}${j.limits ? ` (${j.limits.join("…")})` : ""}`;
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

/** "in slide": the assembly the node sits in (the kind is the badge before it, never repeated here). */
function parentCaption(scene: SceneData, node: NodeData): TemplateResult | typeof nothing {
  if (node.path === "") {
    return nothing;
  }
  const segments = node.path.split("/");
  const parent = segments.length > 1 ? segments[segments.length - 2] : scene.name;
  return html` <span class="caption muted">in ${parent}</span>`;
}

function kindLabel(kind: string | undefined): string {
  return (
    {
      printed: "Printed part",
      cut: "Cut part",
      sheet: "Sheet part",
      purchased: "Purchased part",
      reference: "Reference",
    }[kind ?? ""] ?? "Part"
  );
}
