// The 3D view: the scene's parts placed by their matrices (z up), picking, selection, ghosting,
// a section plane, edges, and the selected node's handles and connections.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import { ViewHelper } from "three/addons/helpers/ViewHelper.js";
import { api, type HandleData, type MeshData, type NodeData, type SceneData } from "./api";
import type { Axis } from "./dock";
import { connectionMarker, handleMarker, matrix4, removeLabels, touches } from "./markers";
import {
  buildGeometry,
  OUTLINE_PX,
  outlineGeometry,
  outlineMaterial,
  palette,
  refreshPalette,
  tintedMaterial,
} from "./materials";
import { findNode, walk } from "./scene";
import { onThemeChange } from "./theme";

export interface ViewOptions {
  showHandles: boolean;
  showConnections: boolean;
  edges: boolean;
  ghost: boolean;
  isolate: boolean;
  section: { axis: Axis; position: number } | null; // keeps the side below position
}

export interface PickEvent {
  path: string;
  climb: boolean; // the user asked for the parent (alt-click)
}

export class Viewer {
  readonly renderer: THREE.WebGLRenderer;
  private readonly labels = new CSS2DRenderer();
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(35, 1, 1, 100000);
  private readonly controls: OrbitControls;
  private readonly helper: ViewHelper;
  private readonly clock = new THREE.Clock();
  private readonly model = new THREE.Group(); // the parts
  private readonly overlay = new THREE.Group(); // handles, connections
  private readonly clip = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
  private readonly materials: Record<"normal" | "selected" | "ghost", THREE.MeshStandardMaterial>;
  private readonly tint = { value: new THREE.Color(palette.selection) };
  private readonly outlinePx = { value: new THREE.Vector2(1, 1) };
  private readonly outlineMaterial = outlineMaterial(palette.outline, this.outlinePx);
  private readonly sky = new THREE.HemisphereLight(palette.lights.sky, palette.lights.ground, 1.6);
  private readonly sun = new THREE.DirectionalLight(palette.lights.key, 1.6);
  private readonly outlineGeometries = new Map<THREE.BufferGeometry, THREE.BufferGeometry>();
  private readonly edgeMaterial = new THREE.LineBasicMaterial({
    color: palette.edges,
    transparent: true,
    opacity: 0.45,
  });
  private readonly meshData = new Map<string, Promise<MeshData>>();
  private readonly geometries = new Map<string, THREE.BufferGeometry>();
  private readonly edgeGeometries = new Map<THREE.BufferGeometry, THREE.EdgesGeometry>();
  private meshes = new Map<string, THREE.Mesh>(); // by node path
  private data: SceneData | null = null;
  private fitted = false;
  private insets: [number, number, number] = [0, 0, 0]; // covered at the left, right and top
  private axis = { x: 0, y: 0, size: 64, visible: true };
  private untouched = false; // fitted and not moved since: a resize fits again
  private selection = "";
  private highlight: Set<string> = new Set();
  private hidden: ReadonlySet<string> = new Set(); // paths of parts not drawn
  private options: ViewOptions = {
    showHandles: true,
    showConnections: true,
    edges: false,
    ghost: false,
    isolate: false,
    section: null,
  };
  private handlesFor: (partId: string) => Promise<HandleData[]> = async () => [];
  private overlayToken = 0;
  onPick: (event: PickEvent | null) => void = () => {};
  onProgress: (loaded: number, total: number) => void = () => {};
  /** Every mesh of the scene was fetched, or failed. */
  onLoaded: (scene: SceneData) => void = () => {};

  constructor(private readonly host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(window.devicePixelRatio);
    this.renderer.localClippingEnabled = true;
    this.renderer.autoClear = false;
    this.renderer.setClearColor(palette.viewport);
    this.renderer.domElement.setAttribute("role", "img");
    this.renderer.domElement.setAttribute("aria-label", "3D view of the model. Click a part to select it.");
    host.appendChild(this.renderer.domElement);
    this.labels.domElement.className = "labels";
    host.appendChild(this.labels.domElement);

    this.camera.up.set(0, 0, 1);
    this.camera.position.set(400, -600, 400);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.addEventListener("start", () => (this.untouched = false));
    this.helper = new ViewHelper(this.camera, this.renderer.domElement);
    this.helper.center = this.controls.target;

    this.scene.add(this.sky);
    const sun = this.sun;
    sun.position.set(0.4, -0.6, 1);
    this.camera.add(sun);
    this.scene.add(this.camera, this.model, this.overlay);

    const base = { vertexColors: true, metalness: 0.05, roughness: 0.75, side: THREE.DoubleSide };
    this.materials = {
      normal: new THREE.MeshStandardMaterial(base),
      selected: new THREE.MeshStandardMaterial(base),
      ghost: new THREE.MeshStandardMaterial({ ...base, transparent: true, opacity: 0.12, depthWrite: false }),
    };

    tintedMaterial(this.materials.selected, this.tint);
    this.renderer.domElement.addEventListener("pointerdown", (e) => this.pointerDown(e));
    this.renderer.domElement.addEventListener("pointerup", (e) => this.pointerUp(e));
    new ResizeObserver(() => this.resize()).observe(host);
    this.resize();
    this.renderer.setAnimationLoop(() => this.render());
    onThemeChange(() => this.themeChanged());
  }

  /** Read the scene's colors again (the theme changed). */
  private themeChanged(): void {
    const kinds = JSON.stringify(palette.kinds);
    refreshPalette();
    this.renderer.setClearColor(palette.viewport);
    this.tint.value.set(palette.selection);
    this.outlineMaterial.color.set(palette.outline);
    this.sky.color.set(palette.lights.sky);
    this.sky.groundColor.set(palette.lights.ground);
    this.sun.color.set(palette.lights.key);
    this.edgeMaterial.color.set(palette.edges);
    if (JSON.stringify(palette.kinds) !== kinds) {
      // the parts' own colors
      this.setScene(this.data);
    } else {
      this.updateOverlay();
    }
  }

  /** Where the part handles for the overlay come from (the store's part information). */
  setHandleSource(source: (partId: string) => Promise<HandleData[]>): void {
    this.handlesFor = source;
  }

  /** Show a scene: build its meshes (sharing each part's geometry) and fit it the first time. */
  setScene(data: SceneData | null, fit = false): void {
    const sameScene = this.data?.name === data?.name && this.data?.root.class === data?.root.class;
    this.data = data;
    this.model.clear();
    this.meshes = new Map();
    if (!data) {
      this.updateOverlay();
      return;
    }
    const parts = partNodes(data.root);
    let loaded = 0;
    this.onProgress(0, parts.length);
    const pending = parts.map((node) =>
      this.addPart(node, palette.kinds[data.parts[node.part!]?.kind ?? "purchased"]).then(() =>
        this.onProgress(++loaded, parts.length),
      ),
    );
    this.applyStyles();
    this.updateOverlay();
    const refit = fit || !sameScene || !this.fitted;
    if (refit) {
      this.fitted = false;
    }
    void Promise.allSettled(pending).then(() => this.meshesSettled(data, refit));
  }

  /** Add a part's mesh, its shape once it is fetched; `fallback` colors what has no color of its own. */
  private async addPart(node: NodeData, fallback: string): Promise<void> {
    const mesh = new THREE.Mesh(new THREE.BufferGeometry(), this.materials.normal);
    mesh.matrixAutoUpdate = false;
    mesh.matrix.copy(matrix4(node.placement));
    mesh.userData.path = node.path;
    this.model.add(mesh);
    this.meshes.set(node.path, mesh);
    mesh.geometry = await this.geometry(node.part!, node.color ?? null, fallback);
    this.applyEdges(mesh);
  }

  /** Every mesh of `data` was fetched, or failed: say so and, if asked, frame the model. */
  private meshesSettled(data: SceneData, refit: boolean): void {
    if (this.data !== data) {
      return;
    }
    this.onLoaded(data);
    if (refit && !this.fitted) {
      this.fit();
      this.fitted = true;
    }
  }

  setSelection(path: string, highlight: Set<string>): void {
    this.selection = path;
    this.highlight = highlight;
    this.applyStyles();
    this.updateOverlay();
  }

  /** Hide the parts at these node paths (a new set for every change). */
  setHidden(paths: ReadonlySet<string>): void {
    if (paths === this.hidden) {
      return;
    }
    this.hidden = paths;
    this.applyStyles();
    this.updateOverlay();
  }

  setOptions(options: Partial<ViewOptions>): void {
    const before = this.options;
    this.options = { ...this.options, ...options };
    if (before.edges !== this.options.edges) {
      for (const mesh of this.meshes.values()) {
        this.applyEdges(mesh);
      }
    }
    this.applySection();
    this.applyStyles();
    if (before.showHandles !== this.options.showHandles || before.showConnections !== this.options.showConnections) {
      this.updateOverlay();
    }
  }

  /** The bounding box of the whole scene (for the section's range). */
  bounds(): THREE.Box3 {
    return new THREE.Box3().setFromObject(this.model);
  }

  /** The free area of the view: pixels at its left and right edges covered by floating panels.
   * The camera frames and centers the model in the rest. */
  setInsets(left: number, right: number, top = 0): void {
    this.insets = [left, right, top];
    this.applyView();
    if (this.untouched) {
      this.fit();
    }
  }

  /** Where the axis helper is drawn (its top left corner, in CSS pixels) and how big; hidden on a phone. */
  setAxis(x: number, y: number, size: number, visible: boolean): void {
    const dim = 128; // the helper's own viewport (three.js ViewHelper)
    this.axis = { x, y, size, visible };
    this.helper.scale.setScalar(size / dim);
    this.helper.location.left = x - (dim - size) / 2;
    this.helper.location.top = y - (dim - size) / 2;
  }

  /** The view offset that centers the scene in the free area. */
  private applyView(): void {
    const [left, right, top] = this.insets;
    const { clientWidth: width, clientHeight: height } = this.host;
    if (!width || !height || (!left && !right && !top)) {
      this.camera.clearViewOffset();
    } else {
      this.camera.setViewOffset(width, height, (right - left) / 2, -top / 2, width, height);
    }
    this.camera.updateProjectionMatrix();
  }

  /** The aspect of the free area (what fit() frames the model in). */
  private freeAspect(): number {
    const { clientWidth: width, clientHeight: height } = this.host;
    const free = Math.max(1, width - this.insets[0] - this.insets[1]);
    return free / Math.max(1, height - this.insets[2]);
  }

  /** Point the camera at the selection (or everything), leaving out what is not drawn. */
  fit(): void {
    const box = boxOf(this.selectedMeshes().filter((mesh) => mesh.visible));
    if (box.isEmpty()) {
      box.copy(boxOf([...this.meshes.values()].filter((mesh) => mesh.visible)));
    }
    if (box.isEmpty()) {
      box.setFromObject(this.model);
    }
    if (box.isEmpty()) {
      return;
    }
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const direction = this.camera.position.clone().sub(this.controls.target).normalize();
    if (direction.lengthSq() === 0) {
      direction.set(0.5, -0.7, 0.5).normalize();
    }
    // the narrower of the vertical and horizontal fields of view (a tall view is narrow)
    const halfFov = Math.atan(
      Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2)) * Math.min(1, this.freeAspect()),
    );
    const distance = (sphere.radius / Math.sin(halfFov)) * 1.1;
    this.controls.target.copy(sphere.center);
    this.camera.position.copy(sphere.center).addScaledVector(direction, distance);
    this.camera.near = Math.max(0.1, distance / 1000);
    this.camera.far = distance * 100;
    this.camera.updateProjectionMatrix();
    this.untouched = true;
  }

  // --- meshes --------------------------------------------------------------------------------

  private geometry(partId: string, color: string | null, fallback: string): Promise<THREE.BufferGeometry> {
    const key = `${partId}|${color ?? ""}|${fallback}`;
    const known = this.geometries.get(key);
    if (known) {
      return Promise.resolve(known);
    }
    let data = this.meshData.get(partId);
    if (!data) {
      data = api.mesh(partId);
      this.meshData.set(partId, data);
      data.catch(() => this.meshData.delete(partId));
    }
    return data.then((mesh) => {
      const geometry = this.geometries.get(key) ?? buildGeometry(mesh, color, fallback);
      this.geometries.set(key, geometry);
      return geometry;
    });
  }

  /** Forget the cached meshes (the sources changed). */
  clearCache(): void {
    this.meshData.clear();
    for (const geometry of this.geometries.values()) {
      geometry.dispose();
    }
    this.geometries.clear();
    this.edgeGeometries.clear();
    for (const hull of this.outlineGeometries.values()) {
      hull.dispose();
    }
    this.outlineGeometries.clear();
  }

  /** A mesh's children: its edge lines when "Edges" is on, and the selected parts' outline. */
  private applyEdges(mesh: THREE.Mesh): void {
    mesh.clear();
    if (!mesh.geometry.getAttribute("position")) {
      return;
    }
    if (this.options.edges) {
      let edges = this.edgeGeometries.get(mesh.geometry);
      if (!edges) {
        edges = new THREE.EdgesGeometry(mesh.geometry, 30);
        this.edgeGeometries.set(mesh.geometry, edges);
      }
      const lines = new THREE.LineSegments(edges, this.edgeMaterial);
      lines.raycast = () => {};
      mesh.add(lines);
    }
    if (this.isSelected(mesh.userData.path)) {
      let hull = this.outlineGeometries.get(mesh.geometry);
      if (!hull) {
        hull = outlineGeometry(mesh.geometry);
        this.outlineGeometries.set(mesh.geometry, hull);
      }
      const outline = new THREE.Mesh(hull, this.outlineMaterial);
      outline.raycast = () => {};
      mesh.add(outline);
    }
  }

  private selectedMeshes(): THREE.Mesh[] {
    const found: THREE.Mesh[] = [];
    for (const [path, mesh] of this.meshes) {
      if (this.isSelected(path)) {
        found.push(mesh);
      }
    }
    return found;
  }

  private isSelected(path: string): boolean {
    if (this.highlight.size) {
      return this.highlight.has(path);
    }
    if (!this.selection) {
      return false;
    }
    return path === this.selection || path.startsWith(this.selection + "/");
  }

  private applyStyles(): void {
    const anySelected = this.highlight.size > 0 || this.selection !== "";
    for (const [path, mesh] of this.meshes) {
      const selected = this.isSelected(path);
      mesh.visible = !this.hidden.has(path) && !(this.options.isolate && anySelected && !selected);
      this.applyEdges(mesh);
      const others = this.options.ghost && anySelected ? this.materials.ghost : this.materials.normal;
      mesh.material = selected ? this.materials.selected : others;
    }
  }

  private applySection(): void {
    const section = this.options.section;
    const planes = section ? [this.clip] : [];
    if (section) {
      const normal = { x: [1, 0, 0], y: [0, 1, 0], z: [0, 0, 1] }[section.axis];
      this.clip.normal.set(-normal[0], -normal[1], -normal[2]);
      this.clip.constant = section.position;
    }
    for (const material of [...Object.values(this.materials), this.edgeMaterial, this.outlineMaterial]) {
      material.clippingPlanes = planes;
      material.needsUpdate = true;
    }
  }

  // --- handles and connections ----------------------------------------------------------------

  private updateOverlay(): void {
    const current = ++this.overlayToken;
    for (const child of this.overlay.children) {
      removeLabels(child);
    }
    this.overlay.clear();
    const data = this.data;
    if (!data) {
      return;
    }
    const node = findNode(data.root, this.selection);
    if (!node || partNodes(node).every((part) => this.hidden.has(part.path))) {
      return; // nothing to mark
    }
    const size = this.markerSize();
    if (this.options.showConnections && (this.selection !== "" || node.kind === "part")) {
      for (const connection of data.connections.filter((c) => touches(c, this.selection))) {
        this.overlay.add(connectionMarker(connection, size));
      }
    }
    if (this.options.showHandles && node.kind === "part") {
      void this.addHandles(node, size, current);
    }
  }

  /** Mark a part's handles, unless the overlay has changed when they are there. */
  private async addHandles(node: NodeData, size: number, current: number): Promise<void> {
    if (!node.part) {
      return;
    }
    const handles = await this.handlesFor(node.part);
    if (current !== this.overlayToken) {
      return;
    }
    const placement = matrix4(node.placement);
    for (const found of handles) {
      this.overlay.add(handleMarker(found, placement, size));
    }
  }

  private markerSize(): number {
    const node = this.data ? findNode(this.data.root, this.selection) : null;
    const box = boxOf(node ? this.selectedMeshes() : []);
    if (box.isEmpty()) {
      box.setFromObject(this.model);
    }
    const size = box.isEmpty() ? 50 : box.getSize(new THREE.Vector3()).length();
    return THREE.MathUtils.clamp(size * 0.08, 2, 40);
  }

  // --- input and drawing -------------------------------------------------------------------------

  private down: { x: number; y: number } | null = null;

  private pointerDown(event: PointerEvent): void {
    if (this.helper.animating) {
      return;
    }
    this.down = { x: event.clientX, y: event.clientY };
  }

  private pointerUp(event: PointerEvent): void {
    const down = this.down;
    this.down = null;
    if (!down || Math.hypot(event.clientX - down.x, event.clientY - down.y) > 4 || event.button !== 0) {
      return;
    }
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (this.axis.visible && this.helper.handleClick(event)) {
      return;
    }
    const pointer = new THREE.Vector2(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      -((event.clientY - rect.top) / rect.height) * 2 + 1,
    );
    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(pointer, this.camera);
    const candidates = [...this.meshes.values()].filter((m) => m.visible && m.material !== this.materials.ghost);
    const hits = raycaster.intersectObjects(candidates, false).filter((hit) => this.inSection(hit.point));
    const path = hits.length ? (hits[0].object.userData.path as string) : null;
    this.onPick(path === null ? null : { path, climb: event.altKey });
  }

  private inSection(point: THREE.Vector3): boolean {
    return !this.options.section || this.clip.distanceToPoint(point) >= 0;
  }

  private resize(): void {
    const width = Math.max(1, this.host.clientWidth);
    const height = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(width, height);
    this.labels.setSize(width, height);
    this.outlinePx.value.set((2 * OUTLINE_PX) / width, (2 * OUTLINE_PX) / height);
    this.camera.aspect = width / height;
    this.applyView();
    if (this.untouched) {
      this.fit();
    }
  }

  private render(): void {
    const delta = this.clock.getDelta();
    if (this.helper.animating) {
      this.helper.update(delta);
    }
    this.controls.update();
    this.renderer.clear();
    this.renderer.render(this.scene, this.camera);
    if (this.axis.visible) {
      this.helper.render(this.renderer);
    }
    this.labels.render(this.scene, this.camera);
  }
}

/** The parts in a node (itself, if it is one). */
function partNodes(node: NodeData): NodeData[] {
  return [...walk(node)].filter((n) => n.kind === "part" && n.part);
}

function boxOf(meshes: THREE.Mesh[]): THREE.Box3 {
  const box = new THREE.Box3();
  for (const mesh of meshes) {
    box.expandByObject(mesh);
  }
  return box;
}
