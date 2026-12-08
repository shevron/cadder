// The shell's layout state and its measuring: which panels are folded, whether the narrow
// column is hidden, where its divider sits (persisted under "ui" in the studio's settings), and
// the free area of the viewport between the floating panels (for framing the model and for
// centering the dock). Both the studio and the changes view use it.

import { normalizeDock } from "./ui";

const SETTINGS_KEY = "cadder-studio-settings";

export interface LayoutState {
  treeCollapsed: boolean;
  infoCollapsed: boolean;
  columnHidden: boolean;
  dividerPx: number; // the tree's height in the narrow column
}

export const DEFAULT_DIVIDER = 240;
const HYSTERESIS = 24; // px of room the labelled dock needs before it comes back from icons
const DEFAULTS: LayoutState = { treeCollapsed: false, infoCollapsed: false, columnHidden: false, dividerPx: DEFAULT_DIVIDER };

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
  private insets: [number, number] = [-1, -1];
  private readonly queries = [COLUMN, COMPACT, OVERLAY].map((q) => matchMedia(q));

  constructor(
    private readonly host: () => HTMLElement | null,
    private readonly changed: () => void,
    private readonly frame: (left: number, right: number) => void,
  ) {
    for (const query of this.queries) query.addEventListener("change", () => this.changed());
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
    } else this.set({ columnHidden: !this.state.columnHidden });
  }
  setDivider(px: number): void {
    this.set({ dividerPx: Math.round(px) });
  }

  /** Measure the floating panels: the free area's insets for the camera and the dock, and the
   * dock's label mode. Call after every render and resize. */
  measure(): void {
    const host = this.host();
    if (!host) return;
    const box = host.getBoundingClientRect();
    const inset = parseFloat(getComputedStyle(host).getPropertyValue("--inset")) || 14;
    let left = 0;
    let right = 0;
    if (!this.overlay) {
      for (const panel of host.querySelectorAll<HTMLElement>(".shell .panel:not(.params)")) {
        const rect = panel.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0 || getComputedStyle(panel).visibility === "hidden") continue;
        if (rect.left + rect.width / 2 < box.left + box.width / 2) left = Math.max(left, rect.right - box.left);
        else right = Math.max(right, box.right - rect.left);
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
    const dockLeft = params && !this.narrow ? Math.max(left, Math.round(params.getBoundingClientRect().right - box.left + inset)) : left;
    shell?.style.setProperty("--dock-left", `${dockLeft}px`);
    shell?.style.setProperty("--dock-right", `${right}px`);
    shell?.style.setProperty("--tree-h", `${this.state.dividerPx}px`);
    this.fitDock(host, box.width - dockLeft - right);
    if (left !== this.insets[0] || right !== this.insets[1]) {
      this.insets = [left, right];
      this.frame(this.overlay ? 0 : left - inset, this.overlay ? 0 : right - inset);
    }
  }

  /** The dock shows its labels while the labelled dock fits in the free area, else icons only
   * (all or none), with a little hysteresis so it does not flicker at the edge. */
  private fitDock(host: HTMLElement, free: number): void {
    const dock = host.querySelector<HTMLElement>(".dock");
    if (!dock) return;
    const was = dock.dataset.icons === "1";
    dock.classList.remove("icons");
    const natural = dock.scrollWidth;
    const icons = natural > free || (was && natural > free - HYSTERESIS);
    dock.classList.toggle("icons", icons);
    dock.dataset.icons = icons ? "1" : "0";
    normalizeDock(dock);
  }
}
