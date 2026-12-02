// The Changes tab: a design diff between two revisions (RFC docs/rfc/studio.md §5.5). In the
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
} from "./diff";
import { type Axis, type DiffItem, type DiffMode, DiffViewer, type View } from "./diffviewer";

type Selected = { kind: "part" | "assembly"; name: string } | null;

const ORDER: Record<string, number> = { changed: 0, added: 1, removed: 2, error: 3, unchanged: 4 };
const INSTANCE_ORDER: Record<string, number> = { modified: 0, moved: 1, added: 2, removed: 3, unchanged: 4 };
const MODES: [DiffMode, string, string][] = [
  ["changes", "Changes", "Added material green, removed red; the rest faint"],
  ["overlay", "Overlay", "Before red and after blue, see-through"],
  ["swipe", "Swipe", "Before left of the line, after right; drag the line"],
  ["before", "Before", "Only the first revision"],
  ["after", "After", "Only the second revision"],
];
const VIEWS: View[] = ["iso", "front", "back", "left", "right", "top", "bottom"];

const fmt = (x: number | null | undefined, digits = 2) => (x === null || x === undefined ? "–" : x.toFixed(digits));
const signed = (x: number | null | undefined, digits = 2) =>
  x === null || x === undefined ? "–" : (x >= 0 ? "+" : "") + x.toFixed(digits);

/** The badge class of a status (moved and modified instances are changes). */
export function badgeClass(status: string): string {
  return status === "moved" || status === "modified" ? "changed" : status;
}

export class CadderChanges extends LitElement {
  private _store!: DiffStore;
  private viewer: DiffViewer | null = null;
  private meshes = new Map<string, Promise<Float32Array>>();
  private shownData: DiffData | null = null;
  private selected: Selected = null;
  private token = 0;
  private loading = false;
  private mode: DiffMode = "changes";
  private userMode = false;
  private opacity = 0.6;
  private split = 0.5;
  private focused: number | null = null;
  private hardware = false;
  private showUnchanged = false;
  private section: { axis: Axis; position: number; flip: boolean; range: [number, number] } | null = null;

  createRenderRoot(): HTMLElement {
    return this;
  }

  /** Where the diff comes from (set once, before the element is shown). */
  set store(store: DiffStore) {
    this._store = store;
    store.addEventListener("change", () => this.storeChanged());
  }

  get store(): DiffStore {
    return this._store;
  }

  firstUpdated(): void {
    this.viewer = new DiffViewer(this.querySelector<HTMLElement>(".diff-view")!);
    this.viewer.onPick = (id) => {
      if (this.selected?.kind !== "assembly") return;
      const item = id === null ? null : this.data?.assemblies.find((a) => a.name === this.selected!.name)?.instances[id];
      this.setFocus(item && item.status !== "unchanged" ? id : null);
    };
    this.storeChanged();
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
      if (part) void this.select({ kind: "part", name: part.name });
      else if (assembly) void this.select({ kind: "assembly", name: assembly.name });
    }
    this.requestUpdate();
  }

  private mesh(id: string | null): Promise<Float32Array | null> {
    if (!id || !this.data) return Promise.resolve(null);
    let found = this.meshes.get(id);
    if (!found) {
      found = decodeTriangles(this.data.meshes[id]);
      this.meshes.set(id, found);
    }
    return found;
  }

  private async item(id: number, status: string, printed: boolean, m: Meshes): Promise<DiffItem> {
    const [A, B, Add, Rem] = await Promise.all([m.meshA, m.meshB, m.meshAdded, m.meshRemoved].map((k) => this.mesh(k)));
    return { id, status, printed, A, B, Add, Rem };
  }

  private async select(selected: Selected): Promise<void> {
    const data = this.data;
    if (!data || !selected || !this.viewer) return;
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
    if (token !== this.token) return;
    this.loading = false;
    if (!this.userMode) this.mode = status === "added" ? "after" : status === "removed" ? "before" : "changes";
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
    if (axis === null || this.section?.axis === axis) this.section = null;
    else {
      const box = this.viewer!.bounds();
      const range: [number, number] = [box.min[axis], box.max[axis]];
      this.section = { axis, range, position: (range[0] + range[1]) / 2, flip: false };
    }
    this.applyOptions();
    this.requestUpdate();
  }

  private dragSplit(event: PointerEvent): void {
    const divider = event.currentTarget as HTMLElement;
    divider.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => {
      const rect = divider.parentElement!.getBoundingClientRect();
      this.split = Math.max(0.02, Math.min(0.98, (e.clientX - rect.left) / rect.width));
      divider.style.left = `${this.split * 100}%`;
      this.applyOptions();
    };
    const up = () => {
      divider.removeEventListener("pointermove", move);
      divider.removeEventListener("pointerup", up);
    };
    divider.addEventListener("pointermove", move);
    divider.addEventListener("pointerup", up);
  }

  // ---- rendering

  render(): TemplateResult {
    return html`
      <div class="changes">
        <aside class="changes-list">
          ${this.store.embedded ? nothing : this.renderPicker()} ${this.renderSummary()} ${this.renderList()}
        </aside>
        <section class="changes-main">
          ${this.renderToolbar()}
          <div class="stage">
            <div class="view diff-view"></div>
            ${this.mode === "swipe" && this.selected
              ? html`<div class="divider" style="left:${this.split * 100}%" @pointerdown=${(e: PointerEvent) => this.dragSplit(e)}></div>`
              : nothing}
            ${this.selected ? this.renderLegend() : nothing} ${this.renderEmpty()}
          </div>
          <div class="changes-details">${this.renderDetails()}</div>
        </section>
      </div>
    `;
  }

  private renderPicker(): TemplateResult {
    const store = this.store;
    const status = store.status;
    const running = status.state === "running";
    const pick = (which: "a" | "b") => html`
      <select
        .value=${store[which]}
        ?disabled=${running}
        @change=${(e: Event) => {
          store[which] = (e.target as HTMLSelectElement).value;
        }}
      >
        ${store.revisions.map((r) => html`<option value=${r.name} ?selected=${r.name === store[which]}>${r.label}</option>`)}
      </select>
    `;
    return html`
      <div class="picker">
        <label>From ${pick("a")}</label>
        <label>To ${pick("b")}</label>
        <div class="row">
          <button class="primary" ?disabled=${running || !store.revisions.length} @click=${() => void store.compare()}>Compare</button>
          ${running ? html`<wa-spinner></wa-spinner><span class="muted">${status.step}…</span>` : nothing}
        </div>
        ${status.state === "error" || store.error
          ? html`<details class="diff-error" open>
              <summary>The diff failed</summary>
              <pre>${store.error || status.error}</pre>
            </details>`
          : nothing}
      </div>
    `;
  }

  private renderSummary(): TemplateResult | typeof nothing {
    const data = this.data;
    if (!data) return nothing;
    const count = (items: { status: string }[], what: string) => {
      const counts: Record<string, number> = {};
      for (const item of items) counts[item.status] = (counts[item.status] ?? 0) + 1;
      return Object.entries(counts)
        .filter(([status]) => status !== "unchanged")
        .map(([status, n]) => html`<span class="badge ${status}">${n} ${what} ${status}</span> `);
    };
    const source = data.source;
    return html`
      <div class="diff-summary">
        <div class="revs"><code>${revisionName(data.a)}</code> → <code>${revisionName(data.b)}</code></div>
        <div>${count(data.parts, "part")}${count(data.assemblies, "assembly")}</div>
        <details>
          <summary>Commits and source changes (${source.log.length} commits, ${source.files.length} files)</summary>
          ${source.log.length ? html`<div class="muted">${source.log.length} commit(s)</div><ul class="mono">${source.log.map((l) => html`<li>${l}</li>`)}</ul>` : nothing}
          ${source.files.length
            ? html`<div class="muted">${source.files.length} source file(s) changed</div>
                <ul class="mono">${source.files.map((f) => html`<li>+${f.added} −${f.deleted} ${f.path}</li>`)}</ul>`
            : nothing}
          ${source.params ? renderDiffText("params", source.params) : nothing}
          ${!source.log.length && !source.files.length && !source.params ? html`<div class="muted">No source changes.</div>` : nothing}
        </details>
        <label class="check">
          <input type="checkbox" .checked=${this.showUnchanged} @change=${() => {
            this.showUnchanged = !this.showUnchanged;
            this.requestUpdate();
          }} /> show unchanged
        </label>
      </div>
    `;
  }

  private renderList(): TemplateResult | typeof nothing {
    const data = this.data;
    if (!data) return nothing;
    const row = (kind: "part" | "assembly", item: { name: string; status: string }) => {
      const on = this.selected?.kind === kind && this.selected.name === item.name;
      return html`<li class=${on ? "sel" : ""} tabindex="0"
        @click=${() => void this.select({ kind, name: item.name })}
        @keydown=${(e: KeyboardEvent) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            void this.select({ kind, name: item.name });
          }
        }}>
        <span class="name">${item.name}</span><span class="badge ${item.status}">${item.status}</span>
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

  private renderToolbar(): TemplateResult {
    const assembly = this.selected?.kind === "assembly";
    return html`
      <div class="toolbar">
        ${MODES.map(
          ([mode, label, title]) =>
            html`<button class=${this.mode === mode ? "on" : ""} title=${title} @click=${() => this.setMode(mode)}>${label}</button>`,
        )}
        <span class="sep"></span>
        <select title="Look from" @change=${(e: Event) => {
          this.viewer?.view((e.target as HTMLSelectElement).value as View);
          (e.target as HTMLSelectElement).value = "";
        }}>
          <option value="">View…</option>
          ${VIEWS.map((v) => html`<option value=${v}>${v}</option>`)}
        </select>
        <button title="Fit everything in view" @click=${() => this.viewer?.fit()}>Fit</button>
        <button title="Frame the added and removed material" @click=${() => this.viewer?.fit(true)}>Zoom to change</button>
        ${this.mode === "overlay" || (this.mode === "changes" && assembly)
          ? html`<label class="range" title=${this.mode === "overlay" ? "Opacity" : "The context's opacity"}>
              opacity
              <input type="range" min="0.1" max="1" step="0.05" .value=${String(this.opacity)} @input=${(e: Event) => {
                this.opacity = Number((e.target as HTMLInputElement).value);
                this.applyOptions();
              }} />
            </label>`
          : nothing}
        ${assembly && this.mode === "changes"
          ? html`<button class=${this.hardware ? "on" : ""} title="Draw the unchanged hardware too" @click=${() => {
              this.hardware = !this.hardware;
              this.applyOptions();
              this.requestUpdate();
            }}>Hardware</button>`
          : nothing}
        <span class="sep"></span>
        ${(["x", "y", "z"] as const).map(
          (axis) =>
            html`<button class=${this.section?.axis === axis ? "on" : ""} title="Cut along ${axis}" @click=${() => this.setSection(axis)}>Section ${axis.toUpperCase()}</button>`,
        )}
        ${this.section
          ? html`<input class="section" type="range"
                .min=${String(this.section.range[0])}
                .max=${String(this.section.range[1])}
                .step=${String((this.section.range[1] - this.section.range[0]) / 400)}
                .value=${String(this.section.position)}
                @input=${(e: Event) => {
                  this.section!.position = Number((e.target as HTMLInputElement).value);
                  this.applyOptions();
                }} />
              <button title="Cut away the other side" @click=${() => {
                this.section!.flip = !this.section!.flip;
                this.applyOptions();
              }}>Flip</button>`
          : nothing}
      </div>
    `;
  }

  private renderLegend(): TemplateResult {
    const data = this.data!;
    const swatch = (color: string, text: string) => html`<span><i style="background:${color}"></i>${text}</span>`;
    const part = this.selectedPart();
    const volume = (x: number | null | undefined) => (x === null || x === undefined ? "" : ` ${fmt(x, 1)} mm³`);
    let items: TemplateResult[];
    if (this.mode === "overlay")
      items = [swatch("#d9483b", `before (${revisionName(data.a)})`), swatch("#2f6fe0", `after (${revisionName(data.b)})`)];
    else if (this.mode === "changes")
      items = [
        swatch("#1b9a55", `added${volume(part?.addedVolume)}`),
        swatch("#d9483b", `removed${volume(part?.removedVolume)}${part ? "" : " / old position"}`),
        ...(part ? [] : [swatch("#2f6fe0", "moved / modified"), swatch("#9aa3b2", "unchanged")]),
      ];
    else items = [html`<span>${this.mode === "swipe" ? "before | after" : this.mode}</span>`];
    return html`<div class="legend">${items}</div>`;
  }

  private renderEmpty(): TemplateResult | typeof nothing {
    const data = this.data;
    let text = "";
    if (!data) {
      text = this.store.embedded
        ? "This report has no diff data."
        : this.store.status.state === "running"
          ? "Building the two revisions…"
          : "Pick two revisions and Compare.";
    } else if (this.loading) text = "Loading…";
    else if (!this.selected) text = "No changes between these revisions.";
    else {
      const part = this.selectedPart();
      if (part && !part.meshA && !part.meshB)
        text = part.status === "unchanged" ? "Unchanged: identical geometry in both revisions." : part.status === "error" ? `Could not be built: ${part.note}` : "No geometry.";
      const assembly = this.selectedAssembly();
      if (assembly && !assembly.instances.length)
        text = assembly.status === "error" ? `Could not be built: ${assembly.note}` : "Unchanged.";
    }
    return text ? html`<div class="empty">${text}</div>` : nothing;
  }

  private selectedPart(): PartDiff | undefined {
    return this.selected?.kind === "part" ? this.data?.parts.find((p) => p.name === this.selected!.name) : undefined;
  }

  private selectedAssembly(): AssemblyDiff | undefined {
    return this.selected?.kind === "assembly" ? this.data?.assemblies.find((a) => a.name === this.selected!.name) : undefined;
  }

  private renderDetails(): TemplateResult | typeof nothing {
    const part = this.selectedPart();
    if (part) return this.renderPartDetails(part);
    const assembly = this.selectedAssembly();
    if (assembly) return this.renderAssemblyDetails(assembly);
    return nothing;
  }

  private renderPartDetails(p: PartDiff): TemplateResult {
    const a = p.before;
    const b = p.after;
    const row = (label: string, before: string, after: string, delta: string, unit: string) =>
      html`<tr><th>${label}</th><td class="num">${before}</td><td class="num">${after}</td><td class="num">${delta}</td><td>${unit}</td></tr>`;
    const size = (s: typeof a, k: number) => (s ? fmt(s.bbox_max[k] - s.bbox_min[k]) : "–");
    const source = this.data!.source.parts[p.name];
    return html`
      <div><strong>${p.name}</strong> <span class="badge ${p.status}">${p.status}</span> ${p.note ? html`<span class="muted">${p.note}</span>` : nothing}</div>
      <table>
        <tr><th></th><th class="num">before</th><th class="num">after</th><th class="num">Δ</th><th></th></tr>
        ${row("Volume", a ? fmt(a.volume, 1) : "–", b ? fmt(b.volume, 1) : "–", signed(p.volume_delta, 1), "mm³")}
        ${[0, 1, 2].map((k) => row(`Size ${"XYZ"[k]}`, size(a, k), size(b, k), p.size_delta ? signed(p.size_delta[k]) : "–", "mm"))}
        ${p.addedVolume !== null
          ? html`${row("Added material", "", "", signed(p.addedVolume, 1), "mm³")}${row("Removed material", "", "", signed(-(p.removedVolume ?? 0), 1), "mm³")}`
          : nothing}
        ${p.shift ? row("Origin shift", "", "", p.shift.map((x) => signed(x)).join("  "), "mm (x y z)") : nothing}
        ${row("Triangles", a ? String(a.triangles) : "–", b ? String(b.triangles) : "–", "", "")}
      </table>
      ${source?.fem ? html`<div class="fem">FEM: ${source.fem}</div>` : nothing}
      ${source ? renderDiffText(source.path || "source", source.diff ?? "") : nothing}
    `;
  }

  private renderAssemblyDetails(assembly: AssemblyDiff): TemplateResult {
    const counts = assembly.counts;
    const summary = ["modified", "moved", "added", "removed"].filter((k) => counts[k]).map((k) => `${counts[k]} ${k}`).join(", ");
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
      if (i.shift?.some((x) => Math.abs(x) > 1e-3)) parts.push(`moved ${i.shift.map((x) => signed(x)).join(" ")} mm${i.rotated ? " (turned)" : ""}`);
      if (i.addedVolume !== null) parts.push(`+${fmt(i.addedVolume, 1)} / −${fmt(i.removedVolume, 1)} mm³`);
      return parts.join("; ");
    };
    return html`
      <div><strong>${assembly.name}</strong> <span class="badge ${assembly.status}">${assembly.status}</span> <span class="muted">${summary || assembly.note}</span></div>
      ${changed.length
        ? html`<table class="instances">
              <tr><th>Status</th><th>Instance</th><th>Change</th></tr>
              ${changed.map(
                ({ instance, id }) => html`<tr class=${this.focused === id ? "sel" : ""} @click=${() => this.setFocus(id)}>
                  <td><span class="badge ${badgeClass(instance.status)}">${instance.status}</span></td>
                  <td>${instance.label}${instance.printed ? "" : html` <span class="muted">(hardware)</span>`}</td>
                  <td>${what(instance)}</td>
                </tr>`,
              )}
            </table>
            <div class="muted">Click an instance (here or in 3D) to show only its change; again to show all.</div>`
        : nothing}
    `;
  }
}

function sorted<T extends { name: string; status: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9) || a.name.localeCompare(b.name));
}

/** A unified diff, colored; no text: the cause is elsewhere. */
function renderDiffText(title: string, text: string): TemplateResult {
  if (!text)
    return html`<details class="src"><summary>Source: ${title} (no textual change: the cause is elsewhere, e.g. the parameters)</summary></details>`;
  return html`
    <details class="src">
      <summary>Source diff: ${title}</summary>
      <pre class="diff">${text.split("\n").map((line) => {
        const kind = line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : line.startsWith("@@") ? "hunk" : "";
        return html`<span class=${kind}>${line}\n</span>`;
      })}</pre>
    </details>
  `;
}

customElements.define("cadder-changes", CadderChanges);
