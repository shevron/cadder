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
import {
  type Axis,
  dock,
  dockButton,
  type DockButton,
  dockGroup,
  dockMore,
  menuItemOf,
  middleSection,
  type Section,
  sectionButtons,
  sectionPill,
} from "./dock";
import { targetOf, valueOf } from "./dom";
import { required } from "./guards";
import { ShellLayout } from "./layout";
import { renderParameters } from "./parameters";
import { parentPath } from "./scene";
import { SettingsPopover } from "./settings";
import { columnToggles, divider } from "./shell";
import { Store } from "./store";
import { renderSync } from "./sync";
import type { Theme } from "./theme";
import { button, checkbox, collapseButton, iconButton, message, segmented } from "./ui";
import { type Badges, renderTree, type TreeState } from "./tree";
import { Viewer } from "./viewer";

type TreeSelection = CustomEvent<{ selection: HTMLElement[] }>;
type ViewSetting = "showHandles" | "showConnections" | "edges" | "ghost";

class CadderStudio extends LitElement {
  private store = new Store();
  private diff = new DiffStore();
  private viewer: Viewer | null = null;
  private settings = new SettingsPopover(
    this.store,
    () => this,
    () => this.requestUpdate(),
  );
  private tree: TreeState = { query: "", expanded: new Set() };
  private tab: "browse" | "changes" = "browse";
  private moreOpen = false; // the dock's More menu (phone width)
  private partInfo: PartInfo | null = null;
  private assemblyDetails: AssemblyDetails | null = null; // of the selected assembly
  private assemblyAsked: { scene: SceneData; path: string } | null = null; // what they were last asked for
  private loadedScene: SceneData | null = null; // the last scene whose meshes are all there
  private progress: [number, number] = [0, 0];
  private isolate = false;
  private section: Section | null = null;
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
  override createRenderRoot(): HTMLElement {
    return this;
  }

  override connectedCallback(): void {
    super.connectedCallback();
    this.store.addEventListener("change", () => this.storeChanged());
    this.store.addEventListener("reloaded", () => this.viewer?.clearCache());
    this.diff.addEventListener("change", () => this.requestUpdate());
    void this.store.start();
  }

  override firstUpdated(): void {
    const host = required(this.querySelector<HTMLElement>("#view"), "the 3D view");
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
    resized.observe(required(this.querySelector(".tree-content"), "the tree")); // its items render and expand after the page's update
  }

  override updated(): void {
    this.layout.measure();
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
    const id = node?.kind === "part" ? node.part : null;
    if (id !== this.partInfo?.id) {
      this.partInfo = null;
      if (id) {
        void store.partInfo(id).then((info) => {
          const now = store.selectedNode();
          if (now?.kind === "part" && now.part === info.id) {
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
    const show = (result: AssemblyInfo | { error: string }): void => {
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

  private toggle(setting: ViewSetting): void {
    this.store.updateSettings({ [setting]: !this.store.settings[setting] });
    this.applyOptions();
  }

  private setSection(axis: Axis | null): void {
    if (axis === null || this.section?.axis === axis) {
      this.section = null;
    } else if (this.viewer) {
      this.section = middleSection(axis, this.viewer.bounds());
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private treeSelected(event: TreeSelection): void {
    const item = event.detail.selection[0];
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
    const path = targetOf(event)?.dataset.node;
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
    const path = targetOf(event)?.dataset.path;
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

  override render(): TemplateResult {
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
          ${store.loading ? html`<wa-spinner></wa-spinner> building…` : nothing}
          ${renderSync(store, this.layout.overlay)}
          ${iconButton("settings", "Settings", () => {} /* wa-popover opens and closes itself on its anchor (`for`) */, { expanded: this.settings.open, id: "settings-cog", class: "settings-cog" })}
        </span>
      </header>
      <main>
        ${this.renderBrowse()}
        <cadder-changes class="workspace" .store=${this.diff} ?hidden=${this.tab !== "changes"}></cadder-changes>
      </main>
      ${this.settings.render()} ${renderFemDialog(store)}
    `;
  }

  /** Browse: the 3D view, and the tree, the details, the parameters and the dock floating over it. */
  private renderBrowse(): TemplateResult {
    const store = this.store;
    const layout = this.layout;
    const infoFolded = layout.state.infoCollapsed && !layout.narrow;
    const toggles = columnToggles(layout);
    const info = renderInfo(store, this.partInfo, this.assemblyDetails);
    return html`
      <div class="workspace browse" ?hidden=${this.tab === "changes"}>
        <div id="view" class="view"></div>
        <div class="shell ${layout.columnOpen ? "" : "column-hidden"}">
          ${toggles.bar}${toggles.open} ${this.renderTreePanel()} ${divider(layout)}
          <aside class="panel info ${infoFolded ? "collapsed" : ""}" aria-label="Details">
            <div class="panel-head">
              <span class="panel-title">Details</span>
              ${collapseButton("Details", infoFolded, () => layout.toggleInfo(), "right")}
            </div>
            <div class="panel-body right">${info.body}</div>
            <div class="panel-actions">${info.actions}</div>
          </aside>
          ${this.renderDock()} ${renderParameters(store, this.layout)}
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

  private renderTreePanel(): TemplateResult {
    const layout = this.layout;
    const folded = layout.state.treeCollapsed && !layout.narrow;
    return html`<aside class="panel tree ${folded ? "collapsed" : ""}" aria-label="Project tree">
      <div class="panel-head">
        <span class="panel-title chip-title">Project tree</span>
        <wa-input
          class="panel-filter"
          size="small"
          placeholder="Filter parts"
          label="Filter parts"
          with-clear
          @input=${(e: Event) => {
            this.tree.query = valueOf(e);
            this.requestUpdate();
          }}
          ><span slot="start" class="ui-icon search" aria-hidden="true"></span
        ></wa-input>
        ${collapseButton("Project tree", folded, () => layout.toggleTree(), "left")}
      </div>
      ${this.renderTreeOptions()}
      <div
        class="panel-body tree-scroll"
        @keydown=${(e: KeyboardEvent) => this.treeKey(e)}
        @wa-selection-change=${(e: TreeSelection) => this.treeSelected(e)}
        @wa-expand=${(e: Event) => this.treeExpanded(e, true)}
        @wa-collapse=${(e: Event) => this.treeExpanded(e, false)}
      >
        <div class="tree-content">${renderTree(this.store, this.tree, this.badges())}</div>
      </div>
    </aside>`;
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
    const nodes = view.type === "assembly" ? diff.instanceStatus(view.name) : new Map<string, string>();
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
    const sections = sectionButtons("d", this.section?.axis, (axis) => this.setSection(axis));
    const { fit, handles, connections, edges, ghost, isolate } = this.dockButtons();
    const groups = this.layout.overlay
      ? [
          // phone width: the four main tools and a menu for the rest
          dockGroup([fit, handles, connections, isolate].map(dockButton)),
          dockMore([...sections, edges, ghost].map(menuItemOf), this.moreOpen, (open) => this.setMore(open)),
        ]
      : [
          dockGroup([dockButton(fit)]),
          dockGroup(sections.map(dockButton)),
          dockGroup([handles, connections, edges, ghost, isolate].map(dockButton)),
        ];
    return dock(groups, "Viewport tools", this.section ? this.renderSection(this.section) : undefined);
  }

  private setMore(open: boolean): void {
    this.moreOpen = open;
    this.requestUpdate();
  }

  private renderSection(section: Section): TemplateResult {
    return sectionPill(section, (position) => {
      section.position = position;
      this.applyOptions();
    });
  }

  private dockButtons(): Record<"fit" | "handles" | "connections" | "edges" | "ghost" | "isolate", DockButton> {
    return {
      fit: {
        id: "d-fit",
        icon: "fit",
        text: "Fit",
        tip: "Fit the selection (or everything) in view",
        onClick: () => this.viewer?.fit(),
      },
      handles: {
        id: "d-handles",
        icon: "handles",
        text: "Handles",
        tip: "The selected part's handles (z: face normal)",
        ...this.toggled("showHandles"),
      },
      connections: {
        id: "d-connections",
        icon: "connections",
        text: "Connections",
        tip: "The selection's connections",
        ...this.toggled("showConnections"),
      },
      edges: { id: "d-edges", icon: "edges", text: "Edges", tip: "Draw edges", ...this.toggled("edges") },
      ghost: {
        id: "d-ghost",
        icon: "ghost",
        text: "Ghost",
        tip: "Fade everything but the selection",
        ...this.toggled("ghost"),
      },
      isolate: {
        id: "d-isolate",
        icon: "isolate",
        text: "Isolate",
        tip: "Show only the selection (click: select, again or alt-click: parent, empty space: whole assembly)",
        pressed: this.isolate,
        onClick: () => this.toggleIsolate(),
      },
    };
  }

  /** The state of a dock button for a setting that is on or off. */
  private toggled(setting: ViewSetting): Pick<DockButton, "pressed" | "onClick"> {
    return { pressed: this.store.settings[setting], onClick: () => this.toggle(setting) };
  }

  private toggleIsolate(): void {
    this.isolate = !this.isolate;
    this.applyOptions();
    this.requestUpdate();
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

declare global {
  interface Window {
    cadder: { setTheme(theme: Theme): void };
  }
}

// the console's way to the theme until Settings has one: cadder.setTheme("dark" | "light" | "system")
window.cadder = {
  setTheme: (theme: Theme) => document.querySelector<CadderStudio>("cadder-studio")?.setTheme(theme),
};
