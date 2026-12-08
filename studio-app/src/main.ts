// cadder studio: browse a cadder project's assemblies and parts in 3D (RFC docs/rfc/studio.md §5).

// the theme without Web Awesome's native element styles (the toolbar's buttons are plain)
import "@awesome.me/webawesome/dist/styles/layers.css";
import "@awesome.me/webawesome/dist/styles/themes/default.css";
import "../design/tokens.css";
import "./wa-theme.css";
import "@awesome.me/webawesome/dist/components/dialog/dialog.js";
import "@awesome.me/webawesome/dist/components/input/input.js";
import "@awesome.me/webawesome/dist/components/split-panel/split-panel.js";
import "@awesome.me/webawesome/dist/components/tree/tree.js";
import "@awesome.me/webawesome/dist/components/tree-item/tree-item.js";
import "./style.css";
import "./ui.css";
import "./changes";

import { html, LitElement, nothing, type TemplateResult } from "lit";
import type { PartInfo } from "./api";
import { DiffStore } from "./diff";
import { renderFemDialog } from "./fem";
import { renderInfo } from "./info";
import { badge, button, field, message, segmented, slider, toggle } from "./ui";
import { parentPath, Store, type Theme } from "./store";
import "./theme";
import { type Badges, renderTree, type TreeState } from "./tree";
import { type Axis, Viewer } from "./viewer";

class CadderStudio extends LitElement {
  private store = new Store();
  private diff = new DiffStore();
  private viewer: Viewer | null = null;
  private tree: TreeState = { query: "", expanded: new Set() };
  private tab: "browse" | "changes" | "settings" = "browse";
  private partInfo: PartInfo | null = null;
  private progress: [number, number] = [0, 0];
  private isolate = false;
  private section: { axis: Axis; position: number; range: [number, number] } | null = null;
  private shownScene: unknown = null;
  private shownView = "";

  // light DOM: the page's styles (Web Awesome's theme, style.css) apply
  createRenderRoot(): HTMLElement {
    return this;
  }

  connectedCallback(): void {
    super.connectedCallback();
    this.store.addEventListener("change", () => this.storeChanged());
    this.store.addEventListener("reloaded", () => this.viewer?.clearCache());
    this.diff.addEventListener("change", () => this.requestUpdate());
    void this.store.start();
  }

  firstUpdated(): void {
    const host = this.querySelector<HTMLElement>("#view")!;
    this.viewer = new Viewer(host);
    this.viewer.setHandleSource(async (id) => (await this.store.partInfo(id)).handles);
    this.viewer.onPick = (pick) => this.picked(pick?.path ?? null, pick?.climb ?? false);
    this.viewer.onProgress = (loaded, total) => {
      this.progress = [loaded, total];
      this.requestUpdate();
    };
    this.applyOptions();
    this.storeChanged();
  }

  setTheme(theme: Theme): void {
    this.store.setTheme(theme);
  }

  private storeChanged(): void {
    const store = this.store;
    const viewer = this.viewer;
    if (viewer) {
      if (store.scene !== this.shownScene) {
        const view = JSON.stringify(store.view);
        viewer.setScene(store.scene, view !== this.shownView);
        this.shownScene = store.scene;
        this.shownView = view;
      }
      viewer.setSelection(store.selection, store.highlight);
    }
    const node = store.selectedNode();
    const id = node?.kind === "part" ? node.part! : null;
    if (id !== this.partInfo?.id) {
      this.partInfo = null;
      if (id) {
        void store.partInfo(id).then((info) => {
          if (store.selectedNode()?.part === info.id) {
            this.partInfo = info;
            this.requestUpdate();
          }
        });
      }
    }
    this.requestUpdate();
  }

  /** A click in 3D: the deepest node; again (or alt-click) climbs to its parent. */
  private picked(path: string | null, climb: boolean): void {
    const store = this.store;
    if (path === null) {
      store.select("");
      return;
    }
    const current = store.selection;
    const inside = current !== "" && (path === current || path.startsWith(current + "/"));
    store.select(climb || inside ? parentPath(inside ? current : path) : path);
  }

  private applyOptions(): void {
    const settings = this.store.settings;
    this.viewer?.setOptions({
      showHandles: settings.showHandles,
      showConnections: settings.showConnections,
      edges: settings.edges,
      ghost: settings.ghost,
      isolate: this.isolate,
      section: this.section && { axis: this.section.axis, position: this.section.position },
    });
  }

  private toggle(setting: "showHandles" | "showConnections" | "edges" | "ghost"): void {
    this.store.updateSettings({ [setting]: !this.store.settings[setting] });
    this.applyOptions();
  }

  private setSection(axis: Axis | null): void {
    if (axis === null || this.section?.axis === axis) this.section = null;
    else {
      const box = this.viewer!.bounds();
      const range: [number, number] = [box.min[axis], box.max[axis]];
      this.section = { axis, range, position: (range[0] + range[1]) / 2 };
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private treeSelected(event: Event): void {
    const item = (event as CustomEvent<{ selection: HTMLElement[] }>).detail.selection[0];
    if (!item) return;
    const store = this.store;
    const { assembly, subpath, path, part } = item.dataset;
    if (assembly !== undefined && subpath !== undefined) {
      store.show({ type: "assembly", name: assembly }, {}, subpath);
    } else if (assembly !== undefined) {
      if (store.view.type === "assembly" && store.view.name === assembly) store.select("");
      else store.show({ type: "assembly", name: assembly });
    } else if (path !== undefined) store.select(path);
    else if (part !== undefined) store.show({ type: "part", id: part });
  }

  private treeExpanded(event: Event, open: boolean): void {
    const path = (event.target as HTMLElement).dataset?.path;
    if (path === undefined) return;
    if (open) this.tree.expanded.add(path);
    else this.tree.expanded.delete(path);
  }

  render(): TemplateResult {
    const store = this.store;
    return html`
      <header class="top">
        <span class="brand">cadder studio</span>
        <span class="project">${store.project?.name ?? ""}</span>
        <nav aria-label="Views">
          ${segmented(
            [
              { value: "browse", label: "Browse" },
              { value: "changes", label: "Changes" },
              { value: "settings", label: "Settings" },
            ] as const,
            this.tab,
            (tab) => {
              this.tab = tab;
              if (tab === "changes") void this.diff.start();
              this.requestUpdate();
            },
            { nav: true },
          )}
        </nav>
        <span class="state">
          ${store.loading ? html`<wa-spinner></wa-spinner> building…` : nothing}
          ${store.sourcesChanged
            ? html`${badge("Sources changed", "warning")}${button("Reload", { kind: "primary", small: true, onClick: () => void store.reload() })}`
            : nothing}
        </span>
      </header>
      <wa-split-panel class="main" position-in-pixels="300" primary="start" ?hidden=${this.tab === "changes"}>
        <aside slot="start" class="left">
          <wa-input
            size="s"
            placeholder="Filter parts"
            label="Filter parts"
            with-clear
            @input=${(e: Event) => {
              this.tree.query = (e.target as HTMLInputElement).value ?? "";
              this.requestUpdate();
            }}
          ><span slot="start" class="ui-icon search" aria-hidden="true"></span></wa-input>
          <div
            class="tree-scroll"
            @wa-selection-change=${(e: Event) => this.treeSelected(e)}
            @wa-expand=${(e: Event) => this.treeExpanded(e, true)}
            @wa-collapse=${(e: Event) => this.treeExpanded(e, false)}
          >
            ${renderTree(store, this.tree, this.badges())}
          </div>
        </aside>
        <wa-split-panel slot="end" class="inner" position="72" primary="end">
          <section slot="start" class="center">
            ${this.renderToolbar()}
            <div class="stage">
              <div id="view" class="view"></div>
              ${this.progress[0] < this.progress[1]
                ? html`<div class="progress">meshes ${this.progress[0]} / ${this.progress[1]}</div>`
                : nothing}
              ${store.error ? renderError(store.error) : nothing}
            </div>
            ${this.renderParameters()}
          </section>
          <aside slot="end" class="right">${renderInfo(store, this.partInfo)}</aside>
        </wa-split-panel>
      </wa-split-panel>
      <cadder-changes class="main" .store=${this.diff} ?hidden=${this.tab !== "changes"}></cadder-changes>
      ${this.tab === "settings" ? this.renderSettings() : nothing}
      ${renderFemDialog(store)}
    `;
  }

  /** The Changes tab's diff, marked in the tree: changed parts, assemblies and nodes. */
  private badges(): Badges | undefined {
    const diff = this.diff;
    if (!diff.data) return undefined;
    const view = this.store.view;
    const nodes: Map<string, string> = view.type === "assembly" ? diff.instanceStatus(view.name) : new Map();
    const inside = new Set<string>();
    for (const path of nodes.keys()) {
      for (let at = path.lastIndexOf("/"); at > 0; at = path.lastIndexOf("/", at - 1)) inside.add(path.slice(0, at));
    }
    return {
      part: (name) => diff.partStatus(name),
      assembly: (name) => diff.assemblyStatus(name),
      node: (path) => nodes.get(path) ?? (inside.has(path) ? "inside" : null),
    };
  }

  private renderToolbar(): TemplateResult {
    const settings = this.store.settings;
    return html`
      <div class="toolbar">
        ${button("Fit", { small: true, title: "Fit the selection (or everything) in view", onClick: () => this.viewer?.fit() })}
        <span class="sep"></span>
        ${(["x", "y", "z"] as const).map((axis) =>
          toggle(`Section ${axis.toUpperCase()}`, this.section?.axis === axis, () => this.setSection(axis), `Cut along ${axis}`),
        )}
        ${this.section
          ? slider({
              label: "Section position",
              class: "section",
              min: this.section.range[0],
              max: this.section.range[1],
              step: (this.section.range[1] - this.section.range[0]) / 400,
              value: this.section.position,
              onInput: (value) => {
                this.section!.position = value;
                this.applyOptions();
              },
            })
          : nothing}
        <span class="sep"></span>
        ${toggle("Handles", settings.showHandles, () => this.toggle("showHandles"), "The selected part's handles (z: face normal)")}
        ${toggle("Connections", settings.showConnections, () => this.toggle("showConnections"), "The selection's connections")}
        ${toggle("Edges", settings.edges, () => this.toggle("edges"), "Draw edges")}
        ${toggle("Ghost", settings.ghost, () => this.toggle("ghost"), "Fade everything but the selection")}
        ${toggle("Isolate", this.isolate, () => {
          this.isolate = !this.isolate;
          this.applyOptions();
          this.requestUpdate();
        }, "Show only the selection")}
        <span class="hint">click: select · again or alt-click: parent · empty space: whole assembly</span>
      </div>
    `;
  }

  private renderParameters(): TemplateResult | typeof nothing {
    const scene = this.store.scene;
    if (!scene || !scene.parameters.length || this.store.view.type !== "assembly") return nothing;
    return html`
      <div class="parameters">
        ${scene.parameters.map((p) => {
          const value = this.store.values[p.name] ?? p.value ?? p.default;
          const [low, high] = p.range ?? [p.default - 100, p.default + 100];
          return html`
            <label title=${p.description}>
              <span class="name">${p.name}</span>
              ${slider({
                label: p.name,
                min: low,
                max: high,
                step: (high - low) / 200,
                value,
                onInput: (v) => this.store.setValue(p.name, v),
              })}
              <span class="value">${Number(value.toPrecision(4))} ${p.unit}</span>
            </label>
          `;
        })}
      </div>
    `;
  }

  private renderSettings(): TemplateResult {
    const store = this.store;
    const bed = store.bed();
    const setBed = (index: 0 | 1, value: string) => {
      const next: [number, number] = [...bed];
      next[index] = Number(value);
      if (next.every((v) => v > 0)) store.updateSettings({ bedMm: next });
    };
    return html`
      <div class="settings">
        <h2>Settings</h2>
        <p class="muted">Kept in this browser.</p>
        <div class="group-head"><h3>Print bed</h3>${button("Use the project's default", { kind: "ghost", small: true, onClick: () => store.updateSettings({ bedMm: null }) })}</div>
        <div class="bed">
          ${field({ label: "x", unit: "mm", number: true, value: String(bed[0]), onChange: (v) => setBed(0, v) })}
          ${field({ label: "y", unit: "mm", number: true, value: String(bed[1]), onChange: (v) => setBed(1, v) })}
        </div>
        <p class="muted">The project's default: ${store.project?.settings.bed_mm.join(" × ")} mm. Used for the print plates.</p>
        <div class="group-head"><h3>Largest print height</h3>${button("Use the project's default", { kind: "ghost", small: true, onClick: () => store.updateSettings({ heightMm: null }) })}</div>
        <div class="bed">
          ${field({
            label: "Height",
            unit: "mm",
            number: true,
            hint: "Empty: not checked",
            value: store.height() === null ? "" : String(store.height()),
            onChange: (text) => {
              if (text === "" || Number(text) > 0) store.updateSettings({ heightMm: text === "" ? null : Number(text) });
            },
          })}
        </div>
        <p class="muted">The project's default: ${store.project?.settings.height_mm ?? "not set"}${store.project?.settings.height_mm ? " mm" : ""}.</p>
        <h3>Gap between parts</h3>
        <div class="bed">
          ${field({
            label: "Gap",
            unit: "mm",
            number: true,
            value: String(store.settings.gapMm),
            onChange: (text) => {
              if (Number(text) >= 0) store.updateSettings({ gapMm: Number(text) });
            },
          })}
        </div>
        ${button("Done", {
          kind: "primary",
          small: true,
          onClick: () => {
            this.tab = "browse";
            this.requestUpdate();
          },
        })}
      </div>
    `;
  }
}

/** An error: what failed and the exception up front, the traceback folded away. */
function renderError(error: string): TemplateResult {
  const lines = error.trimEnd().split("\n");
  const at = lines.findIndex((line) => line.startsWith("Traceback"));
  if (at < 0) return html`<div class="error">${message("danger", html`<strong>Error</strong>`, html`<pre>${error}</pre>`)}</div>`;
  const what = lines.slice(0, at).join("\n").replace(/:$/, "");
  return html`<div class="error">${message(
    "danger",
    html`<strong>${what || "Error"}</strong>`,
    html`<pre>${lines[lines.length - 1]}</pre><details><summary>Traceback</summary><pre>${lines.slice(at).join("\n")}</pre></details>`,
  )}</div>`;
}

customElements.define("cadder-studio", CadderStudio);

// the console's way to the theme until Settings has one: cadder.setTheme("dark" | "light" | "system")
(window as unknown as { cadder: object }).cadder = {
  setTheme: (theme: Theme) => document.querySelector<CadderStudio>("cadder-studio")?.setTheme(theme),
};
