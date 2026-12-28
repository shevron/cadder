// cadder studio: browse a cadder project's assemblies and parts in 3D (docs/design/studio.md).

// the theme without Web Awesome's native element styles (the toolbar's buttons are plain)
import "@awesome.me/webawesome/dist/styles/layers.css";
import "@awesome.me/webawesome/dist/styles/themes/default.css";
import "../design/tokens.css";
import "./wa-theme.css";
import "@awesome.me/webawesome/dist/components/dialog/dialog.js";
import "@awesome.me/webawesome/dist/components/input/input.js";
import "@awesome.me/webawesome/dist/components/popover/popover.js";
import "@awesome.me/webawesome/dist/components/tree/tree.js";
import "@awesome.me/webawesome/dist/components/tree-item/tree-item.js";
import "./style.css";
import "./ui.css";
import "./shell.css";
import "./changes";
import markUrl from "../design/icons/cadder-mark.svg";

import { html, LitElement, nothing, type TemplateResult } from "lit";
import { api, errorText, type AssemblyInfo, type PartInfo, type SceneData } from "./api";
import { DiffStore } from "./diff";
import { renderFemDialog } from "./fem";
import { type AssemblyDetails, renderInfo } from "./info";
import { label } from "./labels";
import { ShellLayout } from "./layout";
import { columnToggles, divider } from "./shell";
import {
  button,
  checkbox,
  collapseButton,
  dock,
  dockButton,
  type DockButton,
  dockGroup,
  dockMore,
  field,
  iconButton,
  message,
  segmented,
  slider,
} from "./ui";
import { defaultPicture, pictureItem, renderPictureSettings } from "./picture";
import { DEFAULT_PICTURE, parentPath, Store, type Theme } from "./store";
import "./theme";
import { type Badges, renderTree, type TreeState } from "./tree";
import { type Axis, Viewer } from "./viewer";

class CadderStudio extends LitElement {
  private store = new Store();
  private diff = new DiffStore();
  private viewer: Viewer | null = null;
  private tree: TreeState = { query: "", expanded: new Set() };
  private tab: "browse" | "changes" = "browse";
  private settingsOpen = false;
  private moreOpen = false; // the dock's More menu (phone width)
  private fieldErrors: Record<string, string> = {};
  private partInfo: PartInfo | null = null;
  private assemblyDetails: AssemblyDetails | null = null; // of the selected assembly
  private assemblyAsked: { scene: SceneData; path: string } | null = null; // what they were last asked for
  private loadedScene: SceneData | null = null; // the last scene whose meshes are all there
  private progress: [number, number] = [0, 0];
  private isolate = false;
  private section: { axis: Axis; position: number; range: [number, number] } | null = null;
  private shownScene: unknown = null;
  private shownView = "";
  private layout = new ShellLayout(
    () => this.querySelector<HTMLElement>(".workspace.browse"),
    () => this.requestUpdate(),
    (f) => {
      this.viewer?.setInsets(f.left, f.right, f.top);
      this.viewer?.setAxis(f.axis.x, f.axis.y, f.axis.size, f.axis.visible);
    },
  );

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
    this.viewer.onLoaded = (scene) => {
      this.loadedScene = scene;
      this.loadAssemblyDetails();
    };
    this.applyOptions();
    this.storeChanged();
    const resized = new ResizeObserver(() => this.layout.measure());
    resized.observe(host);
    resized.observe(this.querySelector(".tree-content")!); // its items render and expand after the page's update
  }

  updated(): void {
    this.layout.measure();
  }

  /** The sync state next to the cog (spec: SyncStatus): never green when the studio cannot tell. */
  private renderSync(): TemplateResult {
    const store = this.store;
    const words = (text: string) => (this.layout.overlay ? nothing : text);
    const tip = (text: string) => html`<wa-tooltip for="sync-state" placement="bottom">${text}</wa-tooltip>`;
    if (store.reloading) {
      return html`<span id="sync-state" class="sync" role="status"><wa-spinner></wa-spinner>Reloading…</span
        >${tip("Reloading the project from its sources.")}`;
    }
    if (store.reloadFailed) {
      return html`<span id="sync-state" class="sync failed" role="status"
          ><span class="ui-icon circle-alert" aria-hidden="true"></span>Could not
          reload${button("Retry", { kind: "ghost", small: true, onClick: () => void store.reload() })}</span
        >${tip("The project could not be reloaded from its sources. Retry, or check the output of the studio.")}`;
    }
    if (store.sourcesChanged) {
      return html`<span id="sync-state" class="sync warning" role="status"
          ><span class="dot"></span>Sources
          changed${button("Reload", { small: true, onClick: () => void store.reload() })}</span
        >${tip("The project's sources changed since they were loaded. Reload to see the new design.")}`;
    }
    if (store.statusUnknown) {
      return html`<span id="sync-state" class="sync unknown" role="status" aria-label="Status unknown"
          ><span class="dot"></span>${words("Status unknown")}</span
        >${tip("The studio cannot tell whether the sources changed: the server does not answer.")}`;
    }
    const when = store.lastChecked ? ` Last checked at ${store.lastChecked.toLocaleTimeString()}.` : "";
    return html`<span id="sync-state" class="sync" role="status" aria-label="Up to date"
        ><span class="dot"></span>${words("Up to date")}</span
      >${tip(`The sources are as they were when the project was loaded.${when}`)}`;
  }

  /** The settings popover sits popover-gap below the top bar: from the cog's bottom edge that is
   * the bar's remaining height plus the gap. */
  private popoverDistance(): number {
    const px = (name: string) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name)) || 0;
    return (px("--topbar-h") - px("--control-h-sm")) / 2 + px("--popover-gap");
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
      viewer.setHidden(store.hidden);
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
    this.loadAssemblyDetails();
    this.requestUpdate();
  }

  /** Ask for the selected assembly's size and mass, once the view has the meshes they come from: the
   * worker answers one request at a time, and measuring parts it hasn't meshed would hold up the view.
   * While a parameter changes, the last ones stay until the new ones are there. */
  private loadAssemblyDetails(): void {
    const store = this.store;
    const scene = store.scene;
    const path = store.selection;
    if (store.view.type !== "assembly" || !scene || store.selectedNode()?.kind !== "assembly") {
      this.assemblyDetails = this.assemblyAsked = null;
      return;
    }
    if (this.assemblyDetails && (this.assemblyDetails.name !== scene.name || this.assemblyDetails.path !== path)) {
      this.assemblyDetails = null;
    }
    if (scene !== this.loadedScene || (this.assemblyAsked?.scene === scene && this.assemblyAsked.path === path)) {
      return;
    }
    const asked = (this.assemblyAsked = { scene, path });
    const show = (result: AssemblyInfo | { error: string }) => {
      if (this.assemblyAsked !== asked) {
        return;
      }
      this.assemblyDetails = { name: scene.name, path, result };
      this.requestUpdate();
    };
    const values = Object.fromEntries(scene.parameters.map((p) => [p.name, p.value ?? p.default]));
    api.assemblyInfo(scene.name, values, path).then(show, (error: unknown) => show({ error: errorText(error) }));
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
    if (axis === null || this.section?.axis === axis) {
      this.section = null;
    } else {
      const box = this.viewer!.bounds();
      const range: [number, number] = [box.min[axis], box.max[axis]];
      this.section = { axis, range, position: (range[0] + range[1]) / 2 };
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private treeSelected(event: Event): void {
    const item = (event as CustomEvent<{ selection: HTMLElement[] }>).detail.selection[0];
    if (!item) {
      return;
    }
    const store = this.store;
    const { assembly, subpath, path, part } = item.dataset;
    if (assembly !== undefined && subpath !== undefined) {
      store.show({ type: "assembly", name: assembly }, {}, subpath);
    } else if (assembly !== undefined) {
      if (store.view.type === "assembly" && store.view.name === assembly) {
        store.select("");
      } else {
        store.show({ type: "assembly", name: assembly });
      }
    } else if (path !== undefined) {
      store.select(path);
    } else if (part !== undefined) {
      store.show({ type: "part", id: part });
    }
  }

  /** H on a tree row hides its node in the 3D view, or shows it again; Shift+H shows only it, or goes back. */
  private treeKey(event: KeyboardEvent): void {
    if (event.key.toLowerCase() !== "h" || event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }
    const path = (event.target as HTMLElement).dataset?.node;
    const node = path === undefined ? null : this.store.nodeAt(path);
    if (!node) {
      return;
    }
    event.preventDefault();
    if (event.shiftKey) {
      this.store.toggleOnly(node);
    } else {
      this.store.toggleHidden(node);
    }
  }

  private treeExpanded(event: Event, open: boolean): void {
    const path = (event.target as HTMLElement).dataset?.path;
    if (path === undefined) {
      return;
    }
    if (open) {
      this.tree.expanded.add(path);
    } else {
      this.tree.expanded.delete(path);
    }
  }

  private showTab(tab: "browse" | "changes"): void {
    this.tab = tab;
    if (tab === "changes") {
      void this.diff.start();
    }
    this.requestUpdate();
  }

  render(): TemplateResult {
    const store = this.store;
    return html`
      <header class="topbar">
        <span class="brand"
          ><img src=${markUrl} alt="" style="width: var(--brand-mark); height: var(--brand-mark)" />cadder studio</span
        >
        <span class="project">${store.project?.name ?? ""}</span>
        <nav aria-label="Views">
          ${segmented(
            [
              { value: "browse", label: "Browse" },
              { value: "changes", label: "Changes" },
            ] as const,
            this.tab,
            (tab) => this.showTab(tab),
            { nav: true },
          )}
        </nav>
        <span class="state">
          ${store.loading ? html`<wa-spinner></wa-spinner> building…` : nothing} ${this.renderSync()}
          ${iconButton("settings", "Settings", () => {} /* wa-popover opens and closes itself on its anchor (`for`) */, { expanded: this.settingsOpen, id: "settings-cog", class: "settings-cog" })}
        </span>
      </header>
      <main>
        ${this.renderBrowse()}
        <cadder-changes class="workspace" .store=${this.diff} ?hidden=${this.tab !== "changes"}></cadder-changes>
      </main>
      ${this.renderSettings()} ${renderFemDialog(store)}
    `;
  }

  /** Browse: the 3D view, and the tree, the details, the parameters and the dock floating over it. */
  private renderBrowse(): TemplateResult {
    const store = this.store;
    const layout = this.layout;
    const narrow = layout.narrow;
    const treeFolded = layout.state.treeCollapsed && !narrow;
    const infoFolded = layout.state.infoCollapsed && !narrow;
    const toggles = columnToggles(layout);
    const info = renderInfo(
      store,
      this.partInfo,
      this.assemblyDetails,
      this.viewer && pictureItem(store, this.viewer),
    );
    return html`
      <div class="workspace browse" ?hidden=${this.tab === "changes"}>
        <div id="view" class="view"></div>
        <div class="shell ${layout.columnOpen ? "" : "column-hidden"}">
          ${toggles.bar}${toggles.open}
          <aside class="panel tree ${treeFolded ? "collapsed" : ""}" aria-label="Project tree">
            <div class="panel-head">
              <span class="panel-title chip-title">Project tree</span>
              <wa-input
                class="panel-filter"
                size="small"
                placeholder="Filter parts"
                label="Filter parts"
                with-clear
                @input=${(e: Event) => {
                  this.tree.query = (e.target as HTMLInputElement).value ?? "";
                  this.requestUpdate();
                }}
                ><span slot="start" class="ui-icon search" aria-hidden="true"></span
              ></wa-input>
              ${collapseButton("Project tree", treeFolded, () => layout.toggleTree(), "left")}
            </div>
            ${this.renderTreeOptions()}
            <div
              class="panel-body tree-scroll"
              @keydown=${(e: KeyboardEvent) => this.treeKey(e)}
              @wa-selection-change=${(e: Event) => this.treeSelected(e)}
              @wa-expand=${(e: Event) => this.treeExpanded(e, true)}
              @wa-collapse=${(e: Event) => this.treeExpanded(e, false)}
            >
              <div class="tree-content">${renderTree(store, this.tree, this.badges())}</div>
            </div>
          </aside>
          ${divider(layout)}
          <aside class="panel info ${infoFolded ? "collapsed" : ""}" aria-label="Details">
            <div class="panel-head">
              <span class="panel-title">Details</span>
              ${collapseButton("Details", infoFolded, () => layout.toggleInfo(), "right")}
            </div>
            <div class="panel-body right">${info.body}</div>
            <div class="panel-actions">${info.actions}</div>
          </aside>
          ${this.renderDock()} ${this.renderParameters()}
          <div class="over">
            ${
              store.selection === "" && store.scene && !store.error
                ? html`<span class="chip">Click a part to select it; click again for its parent</span>`
                : nothing
            }
            ${this.progress[0] < this.progress[1] ? html`<span class="chip">meshes ${this.progress[0]} / ${this.progress[1]}</span>` : nothing}
            ${store.error ? renderError(store.error) : nothing}
            ${store.downloadError ? renderError(store.downloadError) : nothing}
          </div>
        </div>
      </div>
    `;
  }

  /** Under the tree's filter: whether it lists hardware, and the way back from hidden parts. */
  private renderTreeOptions(): TemplateResult {
    const store = this.store;
    const hidden = store.hiddenCount();
    return html`<div class="tree-options">
      ${checkbox("List hardware", store.settings.listHardware, (listHardware) => store.updateSettings({ listHardware }))}
      ${
        hidden
          ? button(`Show all (${hidden})`, {
              kind: "ghost",
              small: true,
              title: "Show the hidden parts again",
              onClick: () => store.showAll(),
            })
          : nothing
      }
    </div>`;
  }

  /** The Changes tab's diff, marked in the tree: changed parts, assemblies and nodes. */
  private badges(): Badges | undefined {
    const diff = this.diff;
    if (!diff.data) {
      return undefined;
    }
    const view = this.store.view;
    const nodes: Map<string, string> = view.type === "assembly" ? diff.instanceStatus(view.name) : new Map();
    const inside = new Set<string>();
    for (const path of nodes.keys()) {
      for (let at = path.lastIndexOf("/"); at > 0; at = path.lastIndexOf("/", at - 1)) {
        inside.add(path.slice(0, at));
      }
    }
    return {
      part: (name) => diff.partStatus(name),
      assembly: (name) => diff.assemblyStatus(name),
      node: (path) => nodes.get(path) ?? (inside.has(path) ? "inside" : null),
    };
  }

  /** The viewport tools: the dock at the bottom center. */
  private renderDock(): TemplateResult {
    const settings = this.store.settings;
    const section = this.section;
    const fit: DockButton = {
      id: "d-fit",
      icon: "fit",
      text: "Fit",
      tip: "Fit the selection (or everything) in view",
      onClick: () => this.viewer?.fit(),
    };
    const sections: DockButton[] = (["x", "y", "z"] as const).map((axis) => ({
      id: `d-section-${axis}`,
      icon: "section-plane",
      text: "Section",
      axis: axis.toUpperCase(),
      tip: `Cut along ${axis}`,
      pressed: section?.axis === axis,
      onClick: () => this.setSection(axis),
    }));
    const handles: DockButton = {
      id: "d-handles",
      icon: "handles",
      text: "Handles",
      tip: "The selected part's handles (z: face normal)",
      pressed: settings.showHandles,
      onClick: () => this.toggle("showHandles"),
    };
    const connections: DockButton = {
      id: "d-connections",
      icon: "connections",
      text: "Connections",
      tip: "The selection's connections",
      pressed: settings.showConnections,
      onClick: () => this.toggle("showConnections"),
    };
    const edges: DockButton = {
      id: "d-edges",
      icon: "edges",
      text: "Edges",
      tip: "Draw edges",
      pressed: settings.edges,
      onClick: () => this.toggle("edges"),
    };
    const ghost: DockButton = {
      id: "d-ghost",
      icon: "ghost",
      text: "Ghost",
      tip: "Fade everything but the selection",
      pressed: settings.ghost,
      onClick: () => this.toggle("ghost"),
    };
    const isolate: DockButton = {
      id: "d-isolate",
      icon: "isolate",
      text: "Isolate",
      tip: "Show only the selection (click: select, again or alt-click: parent, empty space: whole assembly)",
      pressed: this.isolate,
      onClick: () => {
        this.isolate = !this.isolate;
        this.applyOptions();
        this.requestUpdate();
      },
    };
    const pill = section
      ? html`<div class="section-pill">
          <span>Section ${section.axis.toUpperCase()}</span>
          ${slider({
            label: "Section position",
            class: "section",
            min: section.range[0],
            max: section.range[1],
            step: (section.range[1] - section.range[0]) / 400,
            value: section.position,
            onInput: (value) => {
              section.position = value;
              this.applyOptions();
            },
          })}
        </div>`
      : undefined;
    if (this.layout.overlay) {
      // phone width: the four main tools and a menu for the rest
      return dock(
        [
          dockGroup([fit, handles, connections, isolate].map(dockButton)),
          dockMore(
            [...sections, edges, ghost].map((b) => ({
              text: b.text,
              axis: b.axis,
              icon: b.icon,
              pressed: b.pressed,
              onClick: b.onClick,
            })),
            this.moreOpen,
            (open) => {
              this.moreOpen = open;
              this.requestUpdate();
            },
          ),
        ],
        "Viewport tools",
        pill,
      );
    }
    return dock(
      [
        dockGroup([dockButton(fit)]),
        dockGroup(sections.map(dockButton)),
        dockGroup([handles, connections, edges, ghost, isolate].map(dockButton)),
      ],
      "Viewport tools",
      pill,
    );
  }

  /** The model's parameters: a small panel at the bottom left. */
  private renderParameters(): TemplateResult | typeof nothing {
    const scene = this.store.scene;
    if (!scene || !scene.parameters.length || this.store.view.type !== "assembly") {
      return nothing;
    }
    const folded = this.layout.state.paramsCollapsed;
    return html`
      <section class="panel params ${folded ? "collapsed" : ""}" aria-label="Parameters">
        <div class="panel-head" ?hidden=${!folded}>
          <span class="panel-title chip-title">Parameters</span>
          ${folded ? collapseButton("Parameters", true, () => this.layout.toggleParams(), "left") : nothing}
        </div>
        ${folded ? nothing : html`<span class="params-collapse">${collapseButton("Parameters", false, () => this.layout.toggleParams(), "left")}</span>`}
        <div class="panel-body">
          ${scene.parameters.map((p) => {
            const value = this.store.values[p.name] ?? p.value ?? p.default;
            const [low, high] = p.range ?? [p.default - 100, p.default + 100];
            return html`
              <label title=${p.description}>
                <span class="name">${label(p.name)}</span>
                <span class="value">${Number(value.toPrecision(4))} ${p.unit}</span>
                ${slider({
                  label: label(p.name),
                  min: low,
                  max: high,
                  step: (high - low) / 200,
                  value,
                  onInput: (v) => this.store.setValue(p.name, v),
                })}
              </label>
            `;
          })}
        </div>
      </section>
    `;
  }

  /** The settings popover under the cog: appearance and the print plates' inputs. */
  private renderSettings(): TemplateResult {
    const store = this.store;
    const bed = store.bed();
    const errors = this.fieldErrors;
    const check = (key: string, text: string, ok: boolean, problem: string) => {
      if (ok || text === "") {
        delete errors[key];
      } else {
        errors[key] = problem;
      }
      this.requestUpdate();
    };
    const setBed = (index: 0 | 1, value: string) => {
      const next: [number, number] = [...bed];
      next[index] = Number(value);
      if (next.every((v) => v > 0)) {
        store.updateSettings({ bedMm: next });
      }
    };
    const group = (title: string, reset: () => void, resetText: string, atDefault: boolean) =>
      html` <div class="group-head">
        <h3>${title}</h3>
        ${button(html`<span class="ui-icon reset" aria-hidden="true"></span>${resetText}`, { kind: "ghost", small: true, disabled: atDefault, onClick: reset })}
      </div>`;
    const defaults = store.project?.settings;
    const theme = store.settings.theme;
    return html`
      <wa-popover
        id="settings-popover"
        class="settings-popover"
        for="settings-cog"
        placement="bottom-end"
        distance=${this.popoverDistance()}
        ?open=${this.settingsOpen}
        @wa-show=${(e: Event) => {
          if (e.target !== e.currentTarget) {
            return;
          }
          this.settingsOpen = true;
          this.requestUpdate();
        }}
        @wa-after-show=${() => this.querySelector<HTMLElement>("#settings-popover [aria-checked='true'], #settings-popover input")?.focus()}
        @wa-hide=${(e: Event) => {
          if (e.target !== e.currentTarget) {
            return;
          }
          this.settingsOpen = false;
          this.requestUpdate();
        }}
        @wa-after-hide=${(e: Event) => {
          if (e.target !== e.currentTarget) {
            return;
          }
          this.fieldErrors = {}; // an invalid value is gone: the fields show the stored values again
          this.requestUpdate();
          this.querySelector<HTMLElement>("#settings-cog")?.focus();
        }}
      >
        <div class="settings" aria-label="Settings" role="group">
          <div class="group-head"><h3>Appearance</h3></div>
          ${segmented(
            [
              { value: "light", label: "Light" },
              { value: "dark", label: "Dark" },
              { value: "system", label: "System" },
            ] as const,
            theme,
            (value) => this.setTheme(value),
            { radio: true, label: "Color theme" },
          )}
          ${group("Print bed", () => store.updateSettings({ bedMm: null }), "Use the project's default", store.settings.bedMm === null)}
          <div class="bed">
            ${field({ label: "x", unit: "mm", number: true, value: String(bed[0]), error: errors.bedX, onChange: (v) => setBed(0, v), onBlur: (v) => check("bedX", v, Number(v) > 0, "Enter a size above 0.") })}
            ${field({ label: "y", unit: "mm", number: true, value: String(bed[1]), error: errors.bedY, onChange: (v) => setBed(1, v), onBlur: (v) => check("bedY", v, Number(v) > 0, "Enter a size above 0.") })}
          </div>
          <p class="muted hint">
            The project's default: ${store.project?.settings.bed_mm.join(" × ")} mm. Used for the print plates.
          </p>
          ${group("Largest print height", () => store.updateSettings({ heightMm: null }), defaults?.height_mm ? "Use the project's default" : "Clear", store.settings.heightMm === null)}
          <div class="bed">
            ${field({
              label: "Largest print height",
              hideLabel: true,
              unit: "mm",
              number: true,
              value: store.height() === null ? "" : String(store.height()),
              error: errors.height,
              onChange: (text) => {
                if (text === "" || Number(text) > 0) {
                  store.updateSettings({ heightMm: text === "" ? null : Number(text) });
                }
              },
              onBlur: (v) => check("height", v, Number(v) > 0, "Enter a height above 0, or leave it empty."),
            })}
          </div>
          <p class="muted hint">
            Empty: not checked. The project's default:
            ${store.project?.settings.height_mm ? `${store.project.settings.height_mm} mm` : "not set"}.
          </p>
          ${group("Gap between parts", () => store.updateSettings({ gapMm: 5 }), "Reset to 5 mm", store.settings.gapMm === 5)}
          <div class="bed">
            ${field({
              label: "Gap between parts",
              hideLabel: true,
              unit: "mm",
              number: true,
              value: String(store.settings.gapMm),
              error: errors.gap,
              onChange: (text) => {
                if (Number(text) >= 0) {
                  store.updateSettings({ gapMm: Number(text) });
                }
              },
              onBlur: (v) => check("gap", v, Number(v) >= 0, "Enter a gap of 0 or more."),
            })}
          </div>
          <p class="muted hint">Between parts on a print plate. Kept in this browser.</p>
          ${group("Pictures (PNG)", () => store.updateSettings({ picture: DEFAULT_PICTURE }), "Reset", defaultPicture(store.settings.picture))}
          ${renderPictureSettings(store)}
        </div>
      </wa-popover>
    `;
  }
}

/** An error: what failed and the exception up front, the traceback folded away. */
function renderError(error: string): TemplateResult {
  const lines = error.trimEnd().split("\n");
  const at = lines.findIndex((line) => line.startsWith("Traceback"));
  if (at < 0) {
    return html`<div class="error">
      ${message("danger", html`<strong>Error</strong>`, html`<pre>${error}</pre>`)}
    </div>`;
  }
  const what = lines.slice(0, at).join("\n").replace(/:$/, "");
  return html`<div class="error">
    ${message(
      "danger",
      html`<strong>${what || "Error"}</strong>`,
      html`<pre>${lines[lines.length - 1]}</pre>
        <details>
          <summary>Traceback</summary>
          <pre>${lines.slice(at).join("\n")}</pre>
        </details>`,
    )}
  </div>`;
}

customElements.define("cadder-studio", CadderStudio);

// the console's way to the theme until Settings has one: cadder.setTheme("dark" | "light" | "system")
(window as unknown as { cadder: object }).cadder = {
  setTheme: (theme: Theme) => document.querySelector<CadderStudio>("cadder-studio")?.setTheme(theme),
};
