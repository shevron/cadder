// The app's state: what is shown (an assembly with its parameter values, or a part), the
// selection, the server's data, and the settings. The view and selection live in the URL's hash
// (#/assembly/machine/frame/end_left?slide_position=0.3, #/part/bracket); the settings in
// localStorage.

import { storedLayout, type LayoutState } from "./layout";
import { applyTheme, storedTheme, type Theme } from "./theme";
import {
  api,
  errorText,
  fetchFile,
  type FemJobData,
  type FemState,
  type NodeData,
  type PartInfo,
  type PlatesData,
  type PlatesQuery,
  type ProjectData,
  type SceneData,
} from "./api";

export { type Theme } from "./theme";

export type View = { type: "assembly"; name: string } | { type: "part"; id: string } | { type: "none" };

/** How the 3D view is saved as a PNG. */
export interface PictureSettings {
  scale: number; // the resolution, relative to the screen's
  crop: boolean; // to the model and a margin
  transparent: boolean; // no background
}

export interface Settings {
  bedMm: [number, number] | null; // null: the project's default
  heightMm: number | null; // the largest print height (null: the project's default)
  gapMm: number; // between parts on a print plate
  picture: PictureSettings;
  showHandles: boolean;
  showConnections: boolean;
  edges: boolean;
  ghost: boolean; // the rest of the scene faded while something is selected
  listHardware: boolean; // list purchased parts in the tree (they are drawn either way)
  theme: Theme; // the color theme (theme.ts)
  ui: LayoutState; // the shell's layout (layout.ts)
}

const SETTINGS_KEY = "cadder-studio-settings";
export const DEFAULT_PICTURE: Readonly<PictureSettings> = { scale: 2, crop: true, transparent: false };
const DEFAULT_SETTINGS: Settings = {
  bedMm: null,
  heightMm: null,
  gapMm: 5,
  picture: DEFAULT_PICTURE,
  showHandles: true,
  showConnections: true,
  edges: false,
  ghost: false,
  listHardware: true,
  theme: "system",
  ui: storedLayout(),
};

/** Whether a node's parts are drawn: all of them, some, or none. */
export type Visibility = "shown" | "partly" | "hidden";

const NONE_HIDDEN: ReadonlySet<string> = new Set();

export class Store extends EventTarget {
  project: ProjectData | null = null;
  view: View = { type: "none" };
  values: Record<string, number> = {};
  scene: SceneData | null = null;
  selection = ""; // a node path ("" is the root)
  highlight: Set<string> = new Set(); // nodes picked from the BOM
  parts = new Map<string, PartInfo>();
  error: string | null = null;
  loading = false;
  /** The files being made and fetched (their URLs), and why the last one failed. */
  downloading = new Set<string>();
  downloadError: string | null = null;
  sourcesChanged = false;
  reloading = false; // a reload is running
  reloadFailed = false; // the last reload failed
  lastChecked: Date | null = null; // when the server last answered the sources check
  statusUnknown = false; // the server does not answer: whether sources changed is not known
  generation = 0;
  settings: Settings = loadSettings();
  /** The print plates of the shown assembly (laid out on request), for the query they were made with. */
  plates: { query: string; data: PlatesData | null; error: string | null } | null = null;
  /** FEM states by part id: first without, then with the geometry compared (FemState.geometry_checked). */
  fem = new Map<string, FemState | { error: string }>();
  /** The FEM check started from the page (by anyone: the server runs one at a time). */
  femJob: FemJobData = { state: "none" };
  /** The FEM picture shown large (a path in femFileUrl's terms), or null. */
  femPicture: { name: string; path: string; version: string; pictures: string[] } | null = null;
  /** The hidden parts' node paths by assembly: kept while the page is open, replaced on every change. */
  private hiddenParts = new Map<string, ReadonlySet<string>>();
  /** By assembly, what the last "show only" hid and what was hidden before it. */
  private beforeOnly = new Map<string, { only: ReadonlySet<string>; before: ReadonlySet<string> }>();
  private femLoading = new Set<string>();
  private femPolling = false;
  private femEpoch = 0; // counts clearFem(): an answer asked for before is dropped
  private requestId = 0;
  private inFlight = false;
  private dirty = false;

  /** Notify the views. */
  changed(): void {
    this.dispatchEvent(new Event("change"));
  }

  async start(): Promise<void> {
    window.addEventListener("hashchange", () => void this.fromHash());
    this.loading = true; // the worker may still be loading the project
    this.changed();
    try {
      this.project = await api.project();
      this.generation = (await api.status()).generation;
    } catch (error) {
      this.fail(error);
      return;
    }
    await this.fromHash();
    void this.pollFem();
    const root = this.project.assembly_trees[0]?.assembly; // the root assembly, or the first top-level one
    if (this.view.type === "none" && root) {
      this.show({ type: "assembly", name: root });
    }
    window.setInterval(() => void this.poll(), 2000);
  }

  /** Show an assembly (with its defaults) or a part. */
  show(view: View, values: Record<string, number> = {}, selection = ""): void {
    this.writeHash(view, values, selection);
  }

  select(path: string): void {
    this.highlight = new Set();
    if (this.view.type === "assembly") {
      this.writeHash(this.view, this.values, path);
    } else {
      this.selection = path;
      this.downloadError = null;
      this.changed();
    }
  }

  /** The node paths of the parts hidden in the assembly shown. */
  get hidden(): ReadonlySet<string> {
    return (this.view.type === "assembly" && this.hiddenParts.get(this.view.name)) || NONE_HIDDEN;
  }

  /** How many of the scene's parts are hidden. */
  hiddenCount(): number {
    return this.scene && this.hidden.size
      ? partPaths(this.scene.root).filter((path) => this.hidden.has(path)).length
      : 0;
  }

  visibility(node: NodeData): Visibility {
    if (!this.hidden.size) {
      return "shown";
    }
    const paths = partPaths(node);
    const hidden = paths.filter((path) => this.hidden.has(path)).length;
    if (hidden === 0) {
      return "shown";
    }
    return hidden === paths.length ? "hidden" : "partly";
  }

  /** Hide a node's parts in the 3D view; show them if they are all hidden. */
  toggleHidden(node: NodeData): void {
    if (this.view.type !== "assembly") {
      return;
    }
    const hidden = new Set(this.hidden);
    const show = this.visibility(node) === "hidden";
    for (const path of partPaths(node)) {
      if (show) {
        hidden.delete(path);
      } else {
        hidden.add(path);
      }
    }
    this.hiddenParts.set(this.view.name, hidden);
    this.changed();
  }

  /** Whether a node's parts are drawn and no others are. */
  isOnlyShown(node: NodeData): boolean {
    if (!this.scene) {
      return false;
    }
    const own = new Set(partPaths(node));
    return partPaths(this.scene.root).every((path) => this.hidden.has(path) !== own.has(path));
  }

  /** Show only a node's parts in the 3D view. If that is what is shown, go back to what was hidden
   * before, or show everything if the parts were hidden one by one. */
  toggleOnly(node: NodeData): void {
    if (this.view.type !== "assembly" || !this.scene) {
      return;
    }
    const name = this.view.name;
    const last = this.beforeOnly.get(name);
    // going from one node to another keeps what was hidden before the first; any other change since doesn't
    const before = last?.only === this.hidden ? last.before : null;
    if (this.isOnlyShown(node)) {
      this.hiddenParts.set(name, before ?? NONE_HIDDEN);
      this.beforeOnly.delete(name);
    } else {
      const own = new Set(partPaths(node));
      const only = new Set(partPaths(this.scene.root).filter((path) => !own.has(path)));
      this.beforeOnly.set(name, { only, before: before ?? this.hidden });
      this.hiddenParts.set(name, only);
    }
    this.changed();
  }

  /** Show every part of the assembly shown again. */
  showAll(): void {
    if (this.view.type === "assembly") {
      this.hiddenParts.delete(this.view.name);
    }
    this.changed();
  }

  highlightPart(partId: string | null): void {
    this.highlight = new Set();
    if (partId && this.scene) {
      for (const node of walk(this.scene.root)) {
        if (node.part === partId) {
          this.highlight.add(node.path);
        }
      }
    }
    this.changed();
  }

  setValue(name: string, value: number): void {
    if (this.view.type !== "assembly") {
      return;
    }
    this.values = { ...this.values, [name]: value };
    this.writeHash(this.view, this.values, this.selection, true);
    if (this.inFlight) {
      // a drag: build the latest value when this one is done
      this.dirty = true;
    } else {
      void this.loadScene();
    }
  }

  updateSettings(changes: Partial<Settings>): void {
    this.settings = { ...this.settings, ...changes, theme: storedTheme(), ui: storedLayout() }; // the theme and the layout are set by their own modules
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(this.settings));
    this.changed();
  }

  /** Set the color theme: "light", "dark" or "system" (the operating system's). Kept in the settings. */
  setTheme(theme: Theme): void {
    applyTheme(theme);
    this.settings = { ...this.settings, theme };
    this.changed();
  }

  /** The selected node of the current scene. */
  selectedNode(): NodeData | null {
    return this.nodeAt(this.selection);
  }

  /** The current scene's node at a path ("" is the root). */
  nodeAt(path: string): NodeData | null {
    if (!this.scene) {
      return null;
    }
    for (const node of walk(this.scene.root)) {
      if (node.path === path) {
        return node;
      }
    }
    return null;
  }

  /** The bed size in use: the settings' or the project's. */
  bed(): [number, number] {
    return this.settings.bedMm ?? this.project?.settings.bed_mm ?? [220, 220];
  }

  /** The largest print height in use: the settings' or the project's (null: not checked). */
  height(): number | null {
    return this.settings.heightMm ?? this.project?.settings.height_mm ?? null;
  }

  /** What the shown assembly's plates are made with (null: no assembly shown). */
  platesQuery(): PlatesQuery | null {
    if (this.view.type !== "assembly") {
      return null;
    }
    return {
      name: this.view.name,
      values: this.values,
      bed: this.bed(),
      height: this.height(),
      gap: this.settings.gapMm,
    };
  }

  /** The plates, if they were laid out for what is shown now. */
  currentPlates(): Store["plates"] {
    const query = this.platesQuery();
    return query && this.plates?.query === JSON.stringify(query) ? this.plates : null;
  }

  /** Lay out the shown assembly's printed parts on print beds. */
  async loadPlates(): Promise<void> {
    const query = this.platesQuery();
    if (!query) {
      return;
    }
    const key = JSON.stringify(query);
    this.plates = { query: key, data: null, error: null };
    this.changed();
    try {
      const data = await api.plates(query);
      if (this.plates?.query === key) {
        this.plates = { query: key, data, error: null };
      }
    } catch (error) {
      if (this.plates?.query === key) {
        this.plates = { query: key, data: null, error: errorText(error) };
      }
    }
    this.changed();
  }

  /** Fetch a file and have the browser save it. Fetched, not linked: making it can take a while and fail. */
  async download(url: string, body?: object): Promise<void> {
    if (this.downloading.has(url)) {
      return;
    }
    this.downloading.add(url);
    this.downloadError = null;
    this.changed();
    try {
      const { name, blob } = await fetchFile(url, body);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000); // the browser may still be reading it
    } catch (error) {
      this.downloadError = `The download failed:\n${errorText(error)}`;
    } finally {
      this.downloading.delete(url);
      this.changed();
    }
  }

  async partInfo(id: string): Promise<PartInfo> {
    const known = this.parts.get(id);
    if (known) {
      return known;
    }
    const info = await api.part(id);
    this.parts.set(id, info);
    return info;
  }

  /** The part's FEM state, or null while it loads (asked for on first use). */
  femState(id: string): FemState | { error: string } | null {
    const known = this.fem.get(id) ?? null;
    if (
      !this.femLoading.has(id) &&
      (!known || ("geometry_checked" in known && !known.geometry_checked && !known.geometry_error))
    ) {
      void this.loadFem(id, known !== null);
    }
    return known;
  }

  /** Fetch the FEM state: quickly, then with the geometry compared (exports the part: seconds). */
  private async loadFem(id: string, geometry: boolean): Promise<void> {
    this.femLoading.add(id);
    const epoch = this.femEpoch;
    try {
      const state = await api.fem(id, geometry);
      if (epoch === this.femEpoch) {
        this.fem.set(id, state);
      }
    } catch (error) {
      if (epoch === this.femEpoch) {
        this.fem.set(id, { error: errorText(error) });
      }
    } finally {
      this.femLoading.delete(id);
      this.changed();
    }
  }

  /** Forget the FEM states (a check ended, the sources changed): they are asked for again. */
  private clearFem(): void {
    this.fem.clear();
    this.femLoading.clear();
    this.femEpoch++;
  }

  showFemPicture(picture: Store["femPicture"]): void {
    this.femPicture = picture;
    this.changed();
  }

  /** Start the official FEM check of a part (``cadder fem NAME --viz``). */
  async runFem(name: string): Promise<void> {
    try {
      this.femJob = await api.startFem(name);
    } catch (error) {
      this.femJob = { state: "finished", part: name, code: null, output: [errorText(error)] };
    }
    this.changed();
    void this.pollFem();
  }

  /** Follow the running FEM check; when it ends, ask for the FEM states again. */
  private async pollFem(): Promise<void> {
    if (this.femPolling) {
      return;
    }
    this.femPolling = true;
    try {
      for (;;) {
        const job = await api.femJob();
        const ended = this.femJob.state === "running" && job.state !== "running";
        this.femJob = job;
        if (ended) {
          this.clearFem();
        }
        this.changed();
        if (job.state !== "running") {
          return;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
      }
    } catch {
      // the server is gone: the next check starts polling again
    } finally {
      this.femPolling = false;
    }
  }

  async reload(): Promise<void> {
    this.reloading = true;
    this.reloadFailed = false;
    this.changed();
    try {
      this.generation = (await api.reload()).generation;
      this.sourcesChanged = false;
      await this.refresh();
    } catch (error) {
      this.reloadFailed = true;
      this.fail(error);
    } finally {
      this.reloading = false;
      this.changed();
    }
  }

  private async refresh(): Promise<void> {
    this.parts.clear();
    this.clearFem();
    this.plates = null;
    this.dispatchEvent(new Event("reloaded"));
    try {
      this.project = await api.project();
    } catch (error) {
      this.fail(error);
      return;
    }
    await this.loadScene();
  }

  private async poll(): Promise<void> {
    try {
      const status = await api.status();
      this.lastChecked = new Date();
      if (this.statusUnknown) {
        this.statusUnknown = false;
        this.changed();
      }
      if (status.generation !== this.generation) {
        this.generation = status.generation;
        await this.refresh();
      }
      if (status.changed !== this.sourcesChanged) {
        this.sourcesChanged = status.changed;
        this.clearFem(); // the geometry may have changed: compare it again
        this.changed();
      }
    } catch {
      // the server is gone or busy: try again later; the status is not known meanwhile
      if (!this.statusUnknown) {
        this.statusUnknown = true;
        this.changed();
      }
    }
  }

  private writeHash(view: View, values: Record<string, number>, selection: string, replace = false): void {
    let hash = "#/";
    if (view.type === "assembly") {
      hash += `assembly/${encodeURIComponent(view.name)}`;
      if (selection) {
        hash += "/" + selection.split("/").map(encodeURIComponent).join("/");
      }
      const query = new URLSearchParams(Object.entries(values).map(([k, v]) => [k, String(v)])).toString();
      if (query) {
        hash += `?${query}`;
      }
    } else if (view.type === "part") {
      hash += `part/${encodeURIComponent(view.id)}`;
    }
    if (hash === window.location.hash) {
      return;
    }
    if (replace) {
      history.replaceState(null, "", hash);
      this.selection = selection;
      this.changed();
    } else {
      window.location.hash = hash;
    }
  }

  private async fromHash(): Promise<void> {
    const [route, query = ""] = window.location.hash.replace(/^#\/?/, "").split("?");
    const [type, name, ...rest] = route.split("/").map(decodeURIComponent);
    let view: View = { type: "none" };
    if (type === "assembly" && name) {
      view = { type: "assembly", name };
    } else if (type === "part" && name) {
      view = { type: "part", id: name };
    }
    const values: Record<string, number> = {};
    for (const [k, v] of new URLSearchParams(query)) {
      if (Number.isFinite(Number(v))) {
        values[k] = Number(v);
      }
    }
    const sameView = JSON.stringify(view) === JSON.stringify(this.view);
    const sameValues = JSON.stringify(values) === JSON.stringify(this.values);
    this.view = view;
    this.values = values;
    this.selection = rest.join("/");
    this.highlight = new Set();
    this.downloadError = null;
    if (!sameView) {
      this.scene = null;
    }
    this.changed();
    if (!sameView || !sameValues) {
      await this.loadScene();
    }
  }

  /** Fetch the current view's scene (the latest request wins). */
  async loadScene(): Promise<void> {
    const id = ++this.requestId;
    const view = this.view;
    this.inFlight = true;
    this.loading = true;
    this.changed();
    try {
      let scene: SceneData | null = null;
      if (view.type === "assembly") {
        scene = await api.assembly(view.name, this.values);
      } else if (view.type === "part") {
        scene = partScene(await this.partInfo(view.id));
      }
      if (id !== this.requestId) {
        return;
      }
      this.scene = scene;
      this.error = null;
    } catch (error) {
      if (id !== this.requestId) {
        return;
      }
      this.fail(error);
    } finally {
      if (id === this.requestId) {
        this.inFlight = false;
        this.loading = false;
        this.changed();
        if (this.dirty) {
          this.dirty = false;
          void this.loadScene();
        }
      }
    }
  }

  private fail(error: unknown): void {
    this.error = errorText(error);
    this.loading = false;
    this.changed();
  }
}

/** A part shown on its own: a scene of one node at the origin. */
function partScene(info: PartInfo): SceneData {
  const identity = [
    [1, 0, 0, 0],
    [0, 1, 0, 0],
    [0, 0, 1, 0],
    [0, 0, 0, 1],
  ];
  return {
    name: info.name,
    description: info.description,
    parameters: [],
    root: {
      name: info.name,
      path: "",
      kind: "part",
      component: info.name,
      class: info.class,
      placement: identity,
      part: info.id,
    },
    connections: [],
    boms: {},
    problems: [],
    parts: { [info.id]: info },
  };
}

export function* walk(node: NodeData): Generator<NodeData> {
  yield node;
  for (const child of node.children ?? []) {
    yield* walk(child);
  }
}

/** The paths of the parts in a node (its own, if it is a part). */
function partPaths(node: NodeData): string[] {
  return [...walk(node)].filter((n) => n.kind === "part").map((n) => n.path);
}

/** The parent path of a node ("" for the root's children). */
export function parentPath(path: string): string {
  const at = path.lastIndexOf("/");
  return at < 0 ? "" : path.slice(0, at);
}

function loadSettings(): Settings {
  try {
    return {
      ...DEFAULT_SETTINGS,
      ...JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}"),
      theme: storedTheme(),
      ui: storedLayout(),
    };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}
