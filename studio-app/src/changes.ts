// The Changes tab: a design diff between two revisions (docs/design/studio.md). In the
// studio it picks the revisions and runs the diff on the server; in the single-file report
// (report.ts) it shows the diff embedded in the page.

import { html, LitElement, nothing, type TemplateResult } from "lit";
import { type AssemblyDiff, decodeTriangles, type DiffData, type DiffStore, type Meshes, type PartDiff } from "./diff";
import { listenerOf } from "./dom";
import { required } from "./guards";
import { ShellLayout } from "./layout";
import { columnToggles, divider, viewModeBar } from "./shell";
import {
  type Axis,
  dock,
  dockButton,
  type DockButton,
  dockGroup,
  dockMore,
  dockSelect,
  type MenuItem,
  menuItemOf,
  middleSection,
  type Section,
  sectionButtons,
  sectionPill,
} from "./dock";
import { renderAssemblyDetails, renderLegend, renderPartDetails, renderSummary } from "./diffinfo";
import { renderPicker } from "./picker";
import { button, changeBadge, checkbox, collapseButton, slider } from "./ui";
import { type DiffItem, type DiffMode, DiffViewer, type View } from "./diffviewer";

const ORDER: Record<string, number> = { changed: 0, added: 1, removed: 2, error: 3, unchanged: 4 };
interface Selection {
  kind: "part" | "assembly";
  name: string;
}

const MODES: [DiffMode, string, string][] = [
  ["changes", "Changes", "Added and removed material; the rest faint"],
  ["overlay", "Overlay", "What exists only before (removed) and only after (added), see-through"],
  ["swipe", "Swipe", "Before left of the line, after right; drag the line"],
  ["before", "Before", "Only the first revision"],
  ["after", "After", "Only the second revision"],
];
/** The mode a change opens in, where that isn't "changes": only one revision has it. */
const MODE_FOR: Record<string, DiffMode> = { added: "after", removed: "before" };
const VIEWS: View[] = ["iso", "front", "back", "left", "right", "top", "bottom"];

export class CadderChanges extends LitElement {
  private diffStore!: DiffStore;
  private viewer: DiffViewer | null = null;
  private meshes = new Map<string, Promise<Float32Array>>();
  private shownData: DiffData | null = null;
  private selected: Selection | null = null;
  private token = 0;
  private loading = false;
  private mode: DiffMode = "changes";
  private userMode = false;
  private opacity = 0.45;
  private split = 0.5;
  private focused: number | null = null;
  private hardware = false;
  private showUnchanged = false;
  private moreOpen = false; // the dock's More menu (phone width)
  private editing = false; // the pickers are unfolded again (after a comparison they fold into one row)
  private section: (Section & { flip: boolean }) | null = null;
  private layout = new ShellLayout(
    () => this,
    () => this.requestUpdate(),
    (f) => {
      this.viewer?.setInsets(f.left, f.right, f.top);
      this.viewer?.setAxis(f.axis.x, f.axis.y, f.axis.size, f.axis.visible);
    },
    "--split-list-max", // the list of changes needs more of the column than the tree does
  );

  override createRenderRoot(): HTMLElement {
    return this;
  }

  /** Where the diff comes from (set once, before the element is shown). */
  set store(store: DiffStore) {
    this.diffStore = store;
    store.addEventListener("change", () => this.storeChanged());
  }

  get store(): DiffStore {
    return this.diffStore;
  }

  override firstUpdated(): void {
    this.viewer = new DiffViewer(required(this.querySelector<HTMLElement>(".diff-view"), "the 3D view"));
    this.viewer.onPick = (id) => this.picked(id);
    this.storeChanged();
    new ResizeObserver(() => this.layout.measure()).observe(this);
  }

  override updated(): void {
    this.layout.measure();
  }

  /** A click on an item in 3D (null: beside them) in an assembly shows only its change. */
  private picked(id: number | null): void {
    const assembly = this.selectedAssembly();
    if (assembly) {
      const item = id === null ? undefined : assembly.instances[id];
      this.setFocus(item && item.status !== "unchanged" ? id : null);
    }
  }

  private get data(): DiffData | null {
    return this.store.data;
  }

  private storeChanged(): void {
    const data = this.store.data;
    if (data !== this.shownData && this.viewer) {
      this.shownData = data;
      this.meshes.clear();
      this.selected = null;
      this.viewer.setItems([], false);
      const part = data && sorted(data.parts).find((p) => p.status !== "unchanged");
      const assembly = data && sorted(data.assemblies).find((a) => a.status !== "unchanged");
      if (part) {
        void this.select({ kind: "part", name: part.name });
      } else if (assembly) {
        void this.select({ kind: "assembly", name: assembly.name });
      }
    }
    this.requestUpdate();
  }

  private mesh(id: string | null): Promise<Float32Array | null> {
    const encoded = id && this.data?.meshes[id];
    if (!encoded) {
      return Promise.resolve(null);
    }
    let found = this.meshes.get(id);
    if (!found) {
      found = decodeTriangles(encoded);
      this.meshes.set(id, found);
    }
    return found;
  }

  private async item(id: number, status: string, printed: boolean, m: Meshes): Promise<DiffItem> {
    const [A, B, Add, Rem] = await Promise.all([
      this.mesh(m.meshA),
      this.mesh(m.meshB),
      this.mesh(m.meshAdded),
      this.mesh(m.meshRemoved),
    ]);
    return { id, status, printed, A, B, Add, Rem };
  }

  private itemsOf(diff: PartDiff | AssemblyDiff): Promise<DiffItem>[] {
    return "instances" in diff
      ? diff.instances.map((i, id) => this.item(id, i.status, i.printed, i))
      : [this.item(0, diff.status, true, diff)];
  }

  private async select(selected: Selection): Promise<void> {
    const found = this.find(selected);
    if (!found || !this.viewer) {
      return;
    }
    const token = ++this.token;
    this.selected = selected;
    this.focused = null;
    this.loading = true;
    this.requestUpdate();
    const items = await Promise.all(this.itemsOf(found));
    if (token !== this.token) {
      return;
    }
    this.loading = false;
    if (!this.userMode) {
      this.mode = MODE_FOR[found.status] ?? "changes";
    }
    this.section = null;
    this.applyOptions();
    this.viewer.setItems(items, selected.kind === "assembly", false);
    this.viewer.fit(this.mode === "changes");
    this.requestUpdate();
  }

  private applyOptions(): void {
    this.viewer?.setOptions({
      mode: this.mode,
      opacity: this.opacity,
      split: this.split,
      focus: this.focused,
      hardware: this.hardware,
      section: this.section && { axis: this.section.axis, position: this.section.position, flip: this.section.flip },
    });
  }

  private setEditing(editing: boolean): void {
    this.editing = editing;
    this.requestUpdate();
  }

  private setMode(mode: DiffMode): void {
    this.mode = mode;
    this.userMode = true;
    this.applyOptions();
    this.requestUpdate();
  }

  private setFocus(id: number | null): void {
    this.focused = this.focused === id ? null : id;
    this.applyOptions();
    this.viewer?.fit(true);
    this.requestUpdate();
  }

  private setSection(axis: Axis | null): void {
    if (axis === null || this.section?.axis === axis) {
      this.section = null;
    } else if (this.viewer) {
      this.section = { ...middleSection(axis, this.viewer.bounds()), flip: false };
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private dragSplit(event: PointerEvent): void {
    const line = listenerOf(event);
    line.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent): void => {
      const rect = this.getBoundingClientRect();
      this.split = Math.max(0.02, Math.min(0.98, (e.clientX - rect.left) / rect.width));
      line.style.left = `${this.split * 100}%`;
      this.applyOptions();
    };
    line.addEventListener("pointermove", move);
    line.addEventListener("pointerup", () => line.removeEventListener("pointermove", move), { once: true });
  }

  // ---- rendering

  override render(): TemplateResult {
    const layout = this.layout;
    const narrow = layout.narrow;
    const listFolded = layout.state.treeCollapsed && !narrow;
    const detailsFolded = layout.state.infoCollapsed && !narrow;
    const toggles = columnToggles(layout);
    const details = this.renderDetails();
    return html`
      <div class="view diff-view"></div>
      ${
        this.mode === "swipe" && this.selected
          ? html`<div
              class="swipe-line"
              style="left:${this.split * 100}%"
              @pointerdown=${(e: PointerEvent) => this.dragSplit(e)}
            ></div>`
          : nothing
      }
      <div class="shell ${layout.columnOpen ? "" : "column-hidden"}">
        ${toggles.bar}${toggles.open}
        <aside class="panel tree changes-list ${listFolded ? "collapsed" : ""}" aria-label="Changes">
          <div class="panel-head">
            <span class="panel-title">Changes</span>
            ${collapseButton("Changes", listFolded, () => layout.toggleTree(), "left")}
          </div>
          <div class="panel-body">
            ${this.store.embedded ? nothing : renderPicker(this.store, this.editing, (editing) => this.setEditing(editing))}
            ${this.renderSummary()} ${this.renderList()}
          </div>
        </aside>
        ${divider(layout)}
        <aside class="panel info changes-detail ${detailsFolded ? "collapsed" : ""}" aria-label="Details">
          <div class="panel-head">
            <span class="panel-title">Details</span>
            ${collapseButton("Details", detailsFolded, () => layout.toggleInfo(), "right")}
          </div>
          <div class="panel-body changes-details">
            ${details === nothing ? html`<p class="muted pad">Select a change to see its details.</p>` : details}
          </div>
        </aside>
        ${this.renderDock()}
        ${viewModeBar(
          MODES.map(([value, label, title]) => ({ value, label, title })),
          this.mode,
          (mode) => this.setMode(mode),
          this.selected && this.data ? renderLegend(this.mode, this.data, this.selectedPart()) : nothing,
        )}
        ${this.renderEmpty()}
      </div>
    `;
  }

  private renderSummary(): TemplateResult | typeof nothing {
    if (!this.data) {
      return nothing;
    }
    return html`
      <div class="diff-summary">
        ${renderSummary(this.data, this.store.embedded)}
        ${checkbox("Show unchanged", this.showUnchanged, (checked) => {
          this.showUnchanged = checked;
          this.requestUpdate();
        })}
      </div>
    `;
  }

  private renderList(): TemplateResult | typeof nothing {
    const data = this.data;
    if (!data) {
      return nothing;
    }
    const parts = this.listed(data.parts);
    const assemblies = this.listed(data.assemblies);
    return html`
      <ul class="diff-items">
        <li class="head">Parts</li>
        ${parts.length ? parts.map((p) => this.renderItem("part", p)) : html`<li class="muted">No parts differ.</li>`}
        <li class="head">Assemblies</li>
        ${assemblies.length ? assemblies.map((a) => this.renderItem("assembly", a)) : html`<li class="muted">No assemblies differ.</li>`}
      </ul>
    `;
  }

  private listed<T extends { name: string; status: string }>(items: T[]): T[] {
    return sorted(items).filter((i) => this.showUnchanged || i.status !== "unchanged");
  }

  private renderItem(kind: "part" | "assembly", { name, status }: { name: string; status: string }): TemplateResult {
    const on = this.selected?.kind === kind && this.selected.name === name;
    return html`<li
      class=${on ? "sel" : ""}
      aria-current=${on ? "true" : nothing}
      tabindex="0"
      @click=${() => void this.select({ kind, name })}
      @keydown=${(e: KeyboardEvent) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          void this.select({ kind, name });
        }
      }}
    >
      <span class="name">${name}</span>${changeBadge(status)}
    </li>`;
  }

  /** The view modes and tools: the dock at the bottom center. */
  private renderDock(): TemplateResult {
    const assembly = this.selected?.kind === "assembly";
    const seeThrough = this.mode === "overlay" || (this.mode === "changes" && assembly);
    const hardware = this.mode === "changes" && assembly ? [this.hardwareButton()] : [];
    const sections = sectionButtons("c", this.section?.axis, (axis) => this.setSection(axis));
    const main = dockGroup(this.fitButtons().map(dockButton));
    const tools: Parameters<typeof dock>[0] = this.layout.overlay
      ? [main, this.renderMore(hardware, seeThrough, sections)]
      : [
          main,
          dockGroup([dockSelect({ label: "Look from", icon: "look-from", placeholder: "Look from", ...this.look() })]),
          seeThrough ? this.renderOpacity() : nothing,
          hardware.length ? dockGroup(hardware.map(dockButton)) : nothing,
          dockGroup(sections.map(dockButton)),
        ];
    return dock(tools, "Diff view tools", this.section ? this.renderSection(this.section) : undefined);
  }

  private fitButtons(): DockButton[] {
    return [
      {
        id: "c-fit",
        icon: "fit",
        text: "Fit",
        tip: "Fit everything in view",
        onClick: () => this.viewer?.fit(),
      },
      {
        id: "c-zoom",
        icon: "zoom-to-change",
        text: "Zoom to change",
        tip: "Frame the added and removed material",
        onClick: () => this.viewer?.fit(true),
      },
    ];
  }

  private hardwareButton(): DockButton {
    return {
      id: "c-hardware",
      icon: "hardware",
      text: "Hardware",
      tip: "Draw the unchanged hardware too",
      pressed: this.hardware,
      onClick: () => {
        this.hardware = !this.hardware;
        this.applyOptions();
        this.requestUpdate();
      },
    };
  }

  /** The choice of a side to look from. */
  private look(): NonNullable<MenuItem["select"]> {
    return {
      options: VIEWS.map((v) => ({ value: v, text: v })),
      onChange: (value) => this.lookFrom(VIEWS.find((view) => view === value)),
    };
  }

  private lookFrom(view: View | undefined): void {
    if (view) {
      this.viewer?.view(view);
    }
  }

  /** The slider of how much shows through (the overlay, or the context behind the changes). */
  private opacitySlider(): NonNullable<MenuItem["slider"]> {
    return {
      min: 0.1,
      max: 1,
      step: 0.05,
      value: this.opacity,
      onInput: (value) => {
        this.opacity = value;
        this.applyOptions();
      },
    };
  }

  private renderOpacity(): TemplateResult {
    const overlay = this.mode === "overlay";
    return html`<span class="range">
      <span class="label">${overlay ? "Opacity" : "Context"}</span>
      ${slider({ label: overlay ? "Opacity" : "The context's opacity", class: "opacity", ...this.opacitySlider() })}
    </span>`;
  }

  /** Phone width: a menu for the tools that don't fit (the opacity slider lives only there). */
  private renderMore(hardware: DockButton[], seeThrough: boolean, sections: DockButton[]): TemplateResult {
    const opacity = {
      text: this.mode === "overlay" ? "Opacity" : "Context opacity",
      slider: this.opacitySlider(),
    };
    const items: MenuItem[] = [
      { text: "Look from", select: this.look() },
      ...hardware.map(menuItemOf),
      ...(seeThrough ? [opacity] : []),
      ...sections.map(menuItemOf),
    ];
    return dockMore(items, this.moreOpen, (open) => this.setMore(open), "c-more");
  }

  private setMore(open: boolean): void {
    this.moreOpen = open;
    this.requestUpdate();
  }

  private renderSection(section: Section & { flip: boolean }): TemplateResult {
    const flip = button(html`<span class="ui-icon flip" aria-hidden="true"></span>Flip`, {
      kind: "ghost",
      small: true,
      title: "Cut away the other side",
      onClick: () => {
        section.flip = !section.flip;
        this.applyOptions();
      },
    });
    return sectionPill(
      section,
      (position) => {
        section.position = position;
        this.applyOptions();
      },
      flip,
    );
  }

  private renderEmpty(): TemplateResult | typeof nothing {
    const text = this.emptyText();
    return text ? html`<div class="empty">${text}</div>` : nothing;
  }

  /** Why the 3D view shows nothing ("": it does show something). */
  private emptyText(): string {
    if (!this.data) {
      return this.noDataText();
    }
    if (this.loading) {
      return "Loading…";
    }
    if (!this.selected) {
      return "No changes between these revisions.";
    }
    const part = this.selectedPart();
    if (part && !part.meshA && !part.meshB) {
      return noGeometryText(part);
    }
    const assembly = this.selectedAssembly();
    if (assembly && !assembly.instances.length) {
      return assembly.status === "error" ? `Could not be built: ${assembly.note}` : "Unchanged.";
    }
    return "";
  }

  private noDataText(): string {
    if (this.store.embedded) {
      return "This report has no diff data.";
    }
    return this.store.status.state === "running" ? "Building the two revisions…" : "Pick two revisions and Compare.";
  }

  /** What `selection` names in the diff. */
  private find(selection: Selection | null): PartDiff | AssemblyDiff | undefined {
    const items = selection?.kind === "part" ? this.data?.parts : this.data?.assemblies;
    return items?.find((item) => item.name === selection?.name);
  }

  private selectedPart(): PartDiff | undefined {
    const found = this.find(this.selected);
    return found && "instances" in found ? undefined : found;
  }

  private selectedAssembly(): AssemblyDiff | undefined {
    const found = this.find(this.selected);
    return found && "instances" in found ? found : undefined;
  }

  private renderDetails(): TemplateResult | typeof nothing {
    const part = this.selectedPart();
    if (part) {
      return renderPartDetails(part, this.data?.source.parts[part.name]);
    }
    const assembly = this.selectedAssembly();
    if (assembly) {
      return renderAssemblyDetails(assembly, this.focused, (id) => this.setFocus(id));
    }
    return nothing;
  }
}

function sorted<T extends { name: string; status: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9) || a.name.localeCompare(b.name));
}

/** Why a part of the diff has no geometry to show. */
function noGeometryText(part: PartDiff): string {
  if (part.status === "unchanged") {
    return "Unchanged: identical geometry in both revisions.";
  }
  return part.status === "error" ? `Could not be built: ${part.note}` : "No geometry.";
}

customElements.define("cadder-changes", CadderChanges);
