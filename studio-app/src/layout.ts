// The shell's layout state and its measuring: which panels are folded, whether the narrow
// column is hidden, where its divider sits (persisted under "ui" in the studio's settings), and
// the free area of the viewport between the floating panels (for framing the model and for
// centering the dock). Both the studio and the changes view use it.

import { normalizeDock } from "./ui";

const SETTINGS_KEY = "cadder-studio-settings";

/** What the viewers need to know of the shell: the covered strips of the view (px from its edges,
 * without the inset) and where the axis helper goes. */
export interface Framing {
  left: number;
  right: number;
  top: number;
  axis: { x: number; y: number; size: number; visible: boolean };
}

export interface LayoutState {
  treeCollapsed: boolean;
  infoCollapsed: boolean;
  columnHidden: boolean;
  dividerPx: number | null; // the tree's height in the narrow column (null: as tall as its content, up to 40%)
  paramsCollapsed: boolean;
}

/** A design token's value as a number (px, or a share for a percentage). */
function tokenNumber(name: string): number {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return (parseFloat(value) || 0) / (value.endsWith("%") ? 100 : 1);
}
const DEFAULTS: LayoutState = {
  treeCollapsed: false,
  infoCollapsed: false,
  columnHidden: false,
  dividerPx: null,
  paramsCollapsed: false,
};

// the breakpoints of the shell (DESIGN.md, Layout)
export const COLUMN = "(max-width: 1279px)"; // one column on the right
export const COMPACT = "(max-width: 800px)"; // a narrower column, an icon-only dock
export const OVERLAY = "(max-width: 700px)"; // not designed: the column is an overlay

/** The persisted layout state. */
export function storedLayout(): LayoutState {
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}").ui;
    return { ...DEFAULTS, ...(saved && typeof saved === "object" ? saved : {}) };
  } catch {
    return { ...DEFAULTS };
  }
}

function saveLayout(state: LayoutState): void {
  try {
    const settings = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}");
    localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...settings, ui: state }));
  } catch {
    // storage unavailable: the layout is not kept
  }
}

/** A shell's layout. ``host`` is the element the panels float in; ``changed`` runs when the
 * layout needs the host to render again; ``frame`` gets the free area's insets (pixels from the
 * host's left and right edges) whenever they change. */
export class ShellLayout {
  state = storedLayout();
  overlayOpen = false; // below OVERLAY the column is an overlay, closed until asked
  private insets: unknown[] = [];
  private readonly queries = [COLUMN, COMPACT, OVERLAY].map((q) => matchMedia(q));

  constructor(
    private readonly host: () => HTMLElement | null,
    private readonly changed: () => void,
    private readonly frame: (framing: Framing) => void,
    private readonly shareToken = "--split-tree-max", // the most of the column the upper panel takes by itself
  ) {
    for (const query of this.queries) {
      query.addEventListener("change", () => this.changed());
    }
  }

  get narrow(): boolean {
    return this.queries[0].matches;
  }
  get compact(): boolean {
    return this.queries[1].matches;
  }
  get overlay(): boolean {
    return this.queries[2].matches;
  }
  /** Is the narrow column showing? */
  get columnOpen(): boolean {
    return this.overlay ? this.overlayOpen : !this.state.columnHidden;
  }

  private set(patch: Partial<LayoutState>): void {
    this.state = { ...this.state, ...patch };
    saveLayout(this.state);
    this.changed();
  }
  toggleTree(): void {
    this.set({ treeCollapsed: !this.state.treeCollapsed });
  }
  toggleInfo(): void {
    this.set({ infoCollapsed: !this.state.infoCollapsed });
  }
  toggleColumn(): void {
    if (this.overlay) {
      this.overlayOpen = !this.overlayOpen;
      this.changed();
    } else {
      this.set({ columnHidden: !this.state.columnHidden });
    }
  }
  /** Drag the divider (px: the tree's height) or give it back to the automatic height (null). */
  setDivider(px: number | null): void {
    this.set({ dividerPx: px === null ? null : Math.round(px) });
  }
  toggleParams(): void {
    this.set({ paramsCollapsed: !this.state.paramsCollapsed });
  }

  /** Measure the floating panels: the free area's insets for the camera and the dock, and the
   * dock's label mode. Call after every render and resize. */
  measure(): void {
    const host = this.host();
    if (!host) {
      return;
    }
    const box = host.getBoundingClientRect();
    const inset = parseFloat(getComputedStyle(host).getPropertyValue("--inset")) || 14;
    let left = 0;
    let right = 0;
    if (!this.overlay) {
      for (const panel of host.querySelectorAll<HTMLElement>(".shell .panel:not(.params)")) {
        const rect = panel.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0 || getComputedStyle(panel).visibility === "hidden") {
          continue;
        }
        if (rect.left + rect.width / 2 < box.left + box.width / 2) {
          left = Math.max(left, rect.right - box.left);
        } else {
          right = Math.max(right, box.right - rect.left);
        }
      }
    }
    left = Math.round(left ? left + inset : inset);
    right = Math.round(right ? right + inset : inset);
    const shell = host.querySelector<HTMLElement>(".shell");
    shell?.style.setProperty("--free-left", `${left}px`);
    shell?.style.setProperty("--free-right", `${right}px`);
    // the parameters panel sits under the tree panel, and the dock stays clear of it
    const params = host.querySelector<HTMLElement>(".shell .panel.params");
    shell?.style.setProperty("--below-tree", params && !this.narrow ? `${params.offsetHeight + inset}px` : "0px");
    const tree = host.querySelector<HTMLElement>(".shell .panel.tree");
    shell?.style.setProperty(
      "--params-top",
      tree ? `${tree.getBoundingClientRect().bottom - box.top + inset}px` : "auto",
    );
    const dockLeft =
      params && !this.narrow
        ? Math.max(left, Math.round(params.getBoundingClientRect().right - box.left + inset))
        : left;
    shell?.style.setProperty("--dock-left", `${dockLeft}px`);
    shell?.style.setProperty("--dock-right", `${right}px`);
    shell?.style.setProperty("--tree-h", `${this.treeHeight(host)}px`);
    // the parameters panel: above the dock in the column layouts, the full free width when that is under 360px
    const free = box.width - left - right;
    shell?.style.setProperty("--params-w", free < tokenNumber("--param-full-w") ? `${free}px` : "var(--tree-w)");
    const zone = host.querySelector<HTMLElement>(".dock-zone"); // the dock and, above it, the section pill
    shell?.style.setProperty("--dock-h", `${zone ? zone.offsetHeight : 0}px`);
    this.fitDock(host, box.width - dockLeft - right);
    // the top band over the view (the Changes mode bar and its legend) counts as covered
    const band = host.querySelector<HTMLElement>(".shell .over.mode-bar");
    const top = band && !this.overlay ? Math.max(0, Math.round(band.getBoundingClientRect().bottom - box.top)) : 0;
    const axisSize = tokenNumber("--axis-size");
    const axisX = left;
    const axisY = (top ? top : 0) + inset;
    const key = [left, right, top, this.overlay].join();
    if (key !== this.insets.join()) {
      this.insets = [left, right, top, this.overlay] as never;
      this.frame({
        left: this.overlay ? 0 : left - inset,
        right: this.overlay ? 0 : right - inset,
        top,
        axis: { x: axisX, y: axisY, size: axisSize, visible: !this.overlay },
      });
    }
  }

  /** The tree's height in the narrow column: dragged, else its content's, up to 40% of the column
   * and leaving the details their minimum. */
  private treeHeight(host: HTMLElement): number {
    const px = (name: string) => parseFloat(getComputedStyle(host).getPropertyValue(name)) || 0;
    const column = host.querySelector<HTMLElement>(".shell")?.clientHeight ?? 0;
    const room = column - 2 * px("--inset") - px("--inset") - px("--panel-min-details"); // the divider's strip too
    const low = px("--panel-min-tree");
    if (this.state.dividerPx !== null) {
      return Math.max(low, Math.min(this.state.dividerPx, room));
    }
    const tree = host.querySelector<HTMLElement>(".shell .panel.tree");
    const body = tree?.querySelector<HTMLElement>(".panel-body");
    const head = tree?.querySelector<HTMLElement>(".panel-head");
    const options = tree?.querySelector<HTMLElement>(".tree-options");
    const content = body && head ? head.offsetHeight + (options?.offsetHeight ?? 0) + body.scrollHeight + 2 : low;
    return Math.max(low, Math.min(content, tokenNumber(this.shareToken) * column, room));
  }

  /** The dock shows its labels while the labelled dock fits in the free area, else icons only
   * (all or none), with a little hysteresis so it does not flicker at the edge. */
  private fitDock(host: HTMLElement, free: number): void {
    const dock = host.querySelector<HTMLElement>(".dock");
    if (!dock) {
      return;
    }
    const was = dock.dataset.icons === "1";
    dock.classList.remove("icons");
    const natural = dock.scrollWidth;
    const icons = natural > free || (was && natural > free - tokenNumber("--dock-hysteresis"));
    dock.classList.toggle("icons", icons);
    dock.dataset.icons = icons ? "1" : "0";
    normalizeDock(dock);
  }
}
