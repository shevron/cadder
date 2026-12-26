// The Changes tab: a design diff between two revisions (docs/design/studio.md). In the
// studio it picks the revisions and runs the diff on the server; in the single-file report
// (report.ts) it shows the diff embedded in the page.

import { html, LitElement, nothing, type TemplateResult } from "lit";
import {
  type AssemblyDiff,
  decodeTriangles,
  type DiffData,
  type DiffStore,
  type InstanceDiff,
  type Meshes,
  type PartDiff,
  revisionName,
  shortRevisionName,
} from "./diff";
import { ShellLayout } from "./layout";
import { columnToggles, divider, viewModeBar } from "./shell";
import {
  changeBadge,
  button,
  checkbox,
  collapseButton,
  dock,
  dockButton,
  type DockButton,
  dockGroup,
  dockMore,
  dockSelect,
  type MenuItem,
  message,
  select,
  slider,
} from "./ui";
import { type Axis, type DiffItem, type DiffMode, DiffViewer, type View } from "./diffviewer";

type Selected = { kind: "part" | "assembly"; name: string } | null;

const ORDER: Record<string, number> = { changed: 0, added: 1, removed: 2, error: 3, unchanged: 4 };
const INSTANCE_ORDER: Record<string, number> = { modified: 0, moved: 1, added: 2, removed: 3, unchanged: 4 };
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

const fmt = (x: number | null | undefined, digits = 2) => (x === null || x === undefined ? "–" : x.toFixed(digits));
const signed = (x: number | null | undefined, digits = 2) =>
  x === null || x === undefined ? "–" : (x >= 0 ? "+" : "") + x.toFixed(digits);

export class CadderChanges extends LitElement {
  private diffStore!: DiffStore;
  private viewer: DiffViewer | null = null;
  private meshes = new Map<string, Promise<Float32Array>>();
  private shownData: DiffData | null = null;
  private selected: Selected = null;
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
  private section: { axis: Axis; position: number; flip: boolean; range: [number, number] } | null = null;
  private layout = new ShellLayout(
    () => this,
    () => this.requestUpdate(),
    (f) => {
      this.viewer?.setInsets(f.left, f.right, f.top);
      this.viewer?.setAxis(f.axis.x, f.axis.y, f.axis.size, f.axis.visible);
    },
    "--split-list-max", // the list of changes needs more of the column than the tree does
  );

  createRenderRoot(): HTMLElement {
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

  firstUpdated(): void {
    this.viewer = new DiffViewer(this.querySelector<HTMLElement>(".diff-view")!);
    this.viewer.onPick = (id) => {
      if (this.selected?.kind !== "assembly") {
        return;
      }
      const item =
        id === null ? null : this.data?.assemblies.find((a) => a.name === this.selected!.name)?.instances[id];
      this.setFocus(item && item.status !== "unchanged" ? id : null);
    };
    this.storeChanged();
    new ResizeObserver(() => this.layout.measure()).observe(this);
  }

  updated(): void {
    this.layout.measure();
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
    if (!id || !this.data) {
      return Promise.resolve(null);
    }
    let found = this.meshes.get(id);
    if (!found) {
      found = decodeTriangles(this.data.meshes[id]);
      this.meshes.set(id, found);
    }
    return found;
  }

  private async item(id: number, status: string, printed: boolean, m: Meshes): Promise<DiffItem> {
    const [A, B, Add, Rem] = await Promise.all(
      [m.meshA, m.meshB, m.meshAdded, m.meshRemoved].map((k) => this.mesh(k)),
    );
    return { id, status, printed, A, B, Add, Rem };
  }

  private async select(selected: Selected): Promise<void> {
    const data = this.data;
    if (!data || !selected || !this.viewer) {
      return;
    }
    const token = ++this.token;
    this.selected = selected;
    this.focused = null;
    this.loading = true;
    this.requestUpdate();
    let items: DiffItem[];
    let status: string;
    if (selected.kind === "part") {
      const part = data.parts.find((p) => p.name === selected.name)!;
      items = [await this.item(0, part.status, true, part)];
      status = part.status;
    } else {
      const assembly = data.assemblies.find((a) => a.name === selected.name)!;
      items = await Promise.all(assembly.instances.map((i, id) => this.item(id, i.status, i.printed, i)));
      status = assembly.status;
    }
    if (token !== this.token) {
      return;
    }
    this.loading = false;
    if (!this.userMode) {
      this.mode = MODE_FOR[status] ?? "changes";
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
    } else {
      const box = this.viewer!.bounds();
      const range: [number, number] = [box.min[axis], box.max[axis]];
      this.section = { axis, range, position: (range[0] + range[1]) / 2, flip: false };
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private dragSplit(event: PointerEvent): void {
    const line = event.currentTarget as HTMLElement;
    line.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => {
      const rect = line.parentElement!.getBoundingClientRect();
      this.split = Math.max(0.02, Math.min(0.98, (e.clientX - rect.left) / rect.width));
      line.style.left = `${this.split * 100}%`;
      this.applyOptions();
    };
    const up = () => {
      line.removeEventListener("pointermove", move);
      line.removeEventListener("pointerup", up);
    };
    line.addEventListener("pointermove", move);
    line.addEventListener("pointerup", up);
  }

  // ---- rendering

  render(): TemplateResult {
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
            ${this.store.embedded ? nothing : this.renderPicker()} ${this.renderSummary()} ${this.renderList()}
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
          this.selected ? this.renderLegend() : nothing,
        )}
        ${this.renderEmpty()}
      </div>
    `;
  }

  private renderPicker(): TemplateResult {
    const store = this.store;
    const status = store.status;
    const running = status.state === "running";
    const pick = (which: "a" | "b", label: string) =>
      select({
        label,
        value: store[which],
        disabled: running,
        options: store.revisions.map((r) => ({ value: r.name, text: r.label })),
        onChange: (value) => (store[which] = value),
      });
    if (this.data && !this.editing) {
      return html`<div class="picker folded">
        <span class="summary-row" title=${`${revisionName(this.data.a)} to ${revisionName(this.data.b)}`}
          >${shortRevisionName(this.data.a)} to ${shortRevisionName(this.data.b)}</span
        >
        ${running ? html`<wa-spinner></wa-spinner>` : nothing}
        ${button("Edit", {
          kind: "ghost",
          small: true,
          onClick: () => {
            this.editing = true;
            this.requestUpdate();
          },
        })}
      </div>`;
    }
    return html`
      <div class="picker">
        <label>From ${pick("a", "From revision")}</label>
        <label>To ${pick("b", "To revision")}</label>
        <div class="row">
          ${button("Compare", {
            kind: "primary",
            disabled: running || !store.revisions.length,
            onClick: () => {
              this.editing = false;
              void store.compare();
            },
          })}
          ${running ? html`<wa-spinner></wa-spinner><span class="muted">${status.step}…</span>` : nothing}
        </div>
        ${
          status.state === "error" || store.error
            ? message(
                "danger",
                html`<strong>The diff failed</strong>`,
                html`<pre>${store.error || status.error}</pre>`,
              )
            : nothing
        }
      </div>
    `;
  }

  private renderSummary(): TemplateResult | typeof nothing {
    const data = this.data;
    if (!data) {
      return nothing;
    }
    const count = (items: { status: string }[], what: string) => {
      const counts: Record<string, number> = {};
      for (const item of items) {
        counts[item.status] = (counts[item.status] ?? 0) + 1;
      }
      return Object.entries(counts)
        .filter(([status]) => status !== "unchanged")
        .map(([status, n]) => html`${changeBadge(status, `${n} ${what} ${status}`)} `);
    };
    const source = data.source;
    return html`
      <div class="diff-summary">
        ${this.store.embedded ? html`<div class="revs"><code>${revisionName(data.a)}</code> → <code>${revisionName(data.b)}</code></div>` : nothing}
        <div>${count(data.parts, "part")}${count(data.assemblies, "assembly")}</div>
        <details>
          <summary>Commits and source changes (${source.log.length} commits, ${source.files.length} files)</summary>
          ${
            source.log.length
              ? html`<div class="muted">${source.log.length} commit(s)</div>
                  <ul class="mono">
                    ${source.log.map((l) => html`<li>${l}</li>`)}
                  </ul>`
              : nothing
          }
          ${
            source.files.length
              ? html`<div class="muted">${source.files.length} source file(s) changed</div>
                  <ul class="mono">
                    ${source.files.map((f) => html`<li>+${f.added} −${f.deleted} ${f.path}</li>`)}
                  </ul>`
              : nothing
          }
          ${source.params ? renderDiffText("params", source.params) : nothing}
          ${!source.log.length && !source.files.length && !source.params ? html`<div class="muted">No source changes.</div>` : nothing}
        </details>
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
    const row = (kind: "part" | "assembly", item: { name: string; status: string }) => {
      const on = this.selected?.kind === kind && this.selected.name === item.name;
      return html`<li
        class=${on ? "sel" : ""}
        aria-current=${on ? "true" : nothing}
        tabindex="0"
        @click=${() => void this.select({ kind, name: item.name })}
        @keydown=${(e: KeyboardEvent) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            void this.select({ kind, name: item.name });
          }
        }}
      >
        <span class="name">${item.name}</span>${changeBadge(item.status)}
      </li>`;
    };
    const shown = <T extends { name: string; status: string }>(items: T[]) =>
      sorted(items).filter((i) => this.showUnchanged || i.status !== "unchanged");
    const parts = shown(data.parts);
    const assemblies = shown(data.assemblies);
    return html`
      <ul class="diff-items">
        <li class="head">Parts</li>
        ${parts.length ? parts.map((p) => row("part", p)) : html`<li class="muted">No parts differ.</li>`}
        <li class="head">Assemblies</li>
        ${assemblies.length ? assemblies.map((a) => row("assembly", a)) : html`<li class="muted">No assemblies differ.</li>`}
      </ul>
    `;
  }

  /** The view modes and tools: the dock at the bottom center. */
  private renderDock(): TemplateResult {
    const assembly = this.selected?.kind === "assembly";
    const section = this.section;
    const fit: DockButton = {
      id: "c-fit",
      icon: "fit",
      text: "Fit",
      tip: "Fit everything in view",
      onClick: () => this.viewer?.fit(),
    };
    const zoom: DockButton = {
      id: "c-zoom",
      icon: "zoom-to-change",
      text: "Zoom to change",
      tip: "Frame the added and removed material",
      onClick: () => this.viewer?.fit(true),
    };
    const hardware: DockButton | null =
      assembly && this.mode === "changes"
        ? {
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
          }
        : null;
    const sections: DockButton[] = (["x", "y", "z"] as const).map((axis) => ({
      id: `c-section-${axis}`,
      icon: "section-plane",
      text: "Section",
      axis: axis.toUpperCase(),
      tip: `Cut along ${axis}`,
      pressed: section?.axis === axis,
      onClick: () => this.setSection(axis),
    }));
    const views = VIEWS.map((v) => ({ value: v, text: v }));
    const look = (value: string) => this.viewer?.view(value as View);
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
          ${button(html`<span class="ui-icon flip" aria-hidden="true"></span>Flip`, {
            kind: "ghost",
            small: true,
            title: "Cut away the other side",
            onClick: () => {
              section.flip = !section.flip;
              this.applyOptions();
            },
          })}
        </div>`
      : undefined;
    if (this.layout.overlay) {
      // phone width: Fit, Zoom to change and a menu for the rest (the opacity slider lives only there)
      const opacity = this.mode === "overlay" || (this.mode === "changes" && assembly);
      const items: MenuItem[] = [
        { text: "Look from", select: { options: views, onChange: look } },
        ...(hardware
          ? [{ text: hardware.text, icon: hardware.icon, pressed: hardware.pressed, onClick: hardware.onClick }]
          : []),
        ...(opacity
          ? [
              {
                text: this.mode === "overlay" ? "Opacity" : "Context opacity",
                slider: {
                  min: 0.1,
                  max: 1,
                  step: 0.05,
                  value: this.opacity,
                  onInput: (value: number) => {
                    this.opacity = value;
                    this.applyOptions();
                  },
                },
              },
            ]
          : []),
        ...sections.map((b) => ({ text: b.text, axis: b.axis, icon: b.icon, pressed: b.pressed, onClick: b.onClick })),
      ];
      return dock(
        [
          dockGroup([fit, zoom].map(dockButton)),
          dockMore(
            items,
            this.moreOpen,
            (open) => {
              this.moreOpen = open;
              this.requestUpdate();
            },
            "c-more",
          ),
        ],
        "Diff view tools",
        pill,
      );
    }
    return dock(
      [
        dockGroup([fit, zoom].map(dockButton)),
        dockGroup([
          dockSelect({
            label: "Look from",
            icon: "look-from",
            placeholder: "Look from",
            options: views,
            onChange: look,
          }),
        ]),
        this.mode === "overlay" || (this.mode === "changes" && assembly)
          ? html`<span class="range">
              <span class="label">${this.mode === "overlay" ? "Opacity" : "Context"}</span>
              ${slider({
                label: this.mode === "overlay" ? "Opacity" : "The context's opacity",
                class: "opacity",
                min: 0.1,
                max: 1,
                step: 0.05,
                value: this.opacity,
                onInput: (value) => {
                  this.opacity = value;
                  this.applyOptions();
                },
              })}
            </span>`
          : nothing,
        hardware ? dockGroup([dockButton(hardware)]) : nothing,
        dockGroup(sections.map(dockButton)),
      ],
      "Diff view tools",
      pill,
    );
  }

  private renderLegend(): TemplateResult {
    const data = this.data!;
    let n = 0;
    // a chip: one or two words, the swatch, the longer meaning in a tooltip
    const chip = (kind: string, text: string, tip: string) => {
      const id = `legend-${++n}`;
      return html`<span id=${id} class="chip"><i class="sw-${kind}"></i>${text}</span
        ><wa-tooltip for=${id} placement="bottom">${tip}</wa-tooltip>`;
    };
    const part = this.selectedPart();
    const volume = (x: number | null | undefined) => (x === null || x === undefined ? "" : ` (${fmt(x, 1)} mm³)`);
    let items: TemplateResult[];
    if (this.mode === "overlay") {
      items = [
        chip(
          "removed",
          `before · ${shortRevisionName(data.a)}`,
          `What exists only in ${revisionName(data.a)}, drawn see-through`,
        ),
        chip(
          "added",
          `after · ${shortRevisionName(data.b)}`,
          `What exists only in ${revisionName(data.b)}, drawn see-through`,
        ),
      ];
    } else if (this.mode === "changes") {
      items = [
        chip("added", "added", `Material that is new${volume(part?.addedVolume)}`),
        chip(
          "removed",
          "removed",
          `Material that is gone${volume(part?.removedVolume)}${part ? "" : ", or the old position of a part that moved"}`,
        ),
        ...(part
          ? []
          : [
              chip("modified", "modified", "A part that moved or changed shape"),
              chip("unchanged", "unchanged", "Parts that did not change, drawn faint"),
            ]),
      ];
    } else {
      items = [html`<span class="chip">${this.mode === "swipe" ? "before | after" : this.mode}</span>`];
    }
    return html`<div class="legend">${items}</div>`;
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

  private selectedPart(): PartDiff | undefined {
    return this.selected?.kind === "part" ? this.data?.parts.find((p) => p.name === this.selected!.name) : undefined;
  }

  private selectedAssembly(): AssemblyDiff | undefined {
    return this.selected?.kind === "assembly"
      ? this.data?.assemblies.find((a) => a.name === this.selected!.name)
      : undefined;
  }

  private renderDetails(): TemplateResult | typeof nothing {
    const part = this.selectedPart();
    if (part) {
      return this.renderPartDetails(part);
    }
    const assembly = this.selectedAssembly();
    if (assembly) {
      return this.renderAssemblyDetails(assembly);
    }
    return nothing;
  }

  private renderPartDetails(p: PartDiff): TemplateResult {
    const a = p.before;
    const b = p.after;
    const row = (label: string, before: string, after: string, delta: string, unit: string) =>
      html`<tr>
        <th>${label}</th>
        <td class="num">${before}</td>
        <td class="num">${after}</td>
        <td class="num">${delta}</td>
        <td>${unit}</td>
      </tr>`;
    const size = (s: typeof a, k: number) => (s ? fmt(s.bbox_max[k] - s.bbox_min[k]) : "–");
    const source = this.data!.source.parts[p.name];
    return html`
      <div>
        <strong>${p.name}</strong> ${changeBadge(p.status)}
        ${p.note ? html`<span class="muted">${p.note}</span>` : nothing}
      </div>
      <table class="ui-table">
        <tr>
          <th></th>
          <th class="num">before</th>
          <th class="num">after</th>
          <th class="num">Δ</th>
          <th></th>
        </tr>
        ${row("Volume", a ? fmt(a.volume, 1) : "–", b ? fmt(b.volume, 1) : "–", signed(p.volume_delta, 1), "mm³")}
        ${[0, 1, 2].map((k) => row(`Size ${"XYZ"[k]}`, size(a, k), size(b, k), p.size_delta ? signed(p.size_delta[k]) : "–", "mm"))}
        ${
          p.addedVolume !== null
            ? html`${row("Added material", "", "", signed(p.addedVolume, 1), "mm³")}${row("Removed material", "", "", signed(-(p.removedVolume ?? 0), 1), "mm³")}`
            : nothing
        }
        ${p.shift ? row("Origin shift", "", "", p.shift.map((x) => signed(x)).join("  "), "mm (x y z)") : nothing}
        ${row("Triangles", a ? String(a.triangles) : "–", b ? String(b.triangles) : "–", "", "")}
      </table>
      ${source?.fem ? html`<div class="fem">FEM: ${source.fem}</div>` : nothing}
      ${source ? renderDiffText(source.path || "source", source.diff ?? "") : nothing}
    `;
  }

  private renderAssemblyDetails(assembly: AssemblyDiff): TemplateResult {
    const counts = assembly.counts;
    const summary = ["modified", "moved", "added", "removed"]
      .filter((k) => counts[k])
      .map((k) => `${counts[k]} ${k}`)
      .join(", ");
    const changed = assembly.instances
      .map((instance, id) => ({ instance, id }))
      .filter(({ instance }) => instance.status !== "unchanged")
      .sort(
        (x, y) =>
          INSTANCE_ORDER[x.instance.status] - INSTANCE_ORDER[y.instance.status] ||
          Number(y.instance.printed) - Number(x.instance.printed) ||
          x.instance.label.localeCompare(y.instance.label),
      );
    const what = (i: InstanceDiff) => {
      const parts: string[] = [];
      if (i.shift?.some((x) => Math.abs(x) > 1e-3)) {
        parts.push(`moved ${i.shift.map((x) => signed(x)).join(" ")} mm${i.rotated ? " (turned)" : ""}`);
      }
      if (i.addedVolume !== null) {
        parts.push(`+${fmt(i.addedVolume, 1)} / −${fmt(i.removedVolume, 1)} mm³`);
      }
      return parts.join("; ");
    };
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
                ${changed.map(
                  ({ instance, id }) =>
                    html`<tr class=${this.focused === id ? "sel" : ""} @click=${() => this.setFocus(id)}>
                      <td>${changeBadge(instance.status)}</td>
                      <td>${instance.label}${instance.printed ? "" : html` <span class="muted">(hardware)</span>`}</td>
                      <td>${what(instance)}</td>
                    </tr>`,
                )}
              </table>
              <div class="muted">Click an instance (here or in 3D) to show only its change; again to show all.</div>`
          : nothing
      }
    `;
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

customElements.define("cadder-changes", CadderChanges);
