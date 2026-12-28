// The 3D view: the scene's parts placed by their matrices (z up), picking, selection, ghosting,
// a section plane, edges, and the selected node's handles and connections.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import { ViewHelper } from "three/addons/helpers/ViewHelper.js";
import {
  api,
  type ConnectionData,
  type HandleData,
  type Matrix,
  type MeshData,
  type NodeData,
  type PartKind,
  type SceneData,
} from "./api";
import { onThemeChange, token } from "./theme";

/** The scene's colors, read from the design tokens (--model-*, --joint-*, --viewport): they
 * follow the theme, so the viewer reads them again when it changes (themeChanged). */
interface Palette {
  viewport: string;
  selection: string; // the tint mixed into a selected part
  outline: string; // the selection's silhouette
  edges: string;
  lights: { sky: string; ground: string; key: string };
  check: string;
  kinds: Record<PartKind, string>; // for parts that nobody colored (cadder.part.PartKind)
  joints: Record<string, string>;
}

function readPalette(): Palette {
  return {
    viewport: token("--viewport"),
    selection: token("--model-selection"),
    outline: token("--model-selection-edge"),
    lights: {
      sky: token("--scene-light-sky"),
      ground: token("--scene-light-ground"),
      key: token("--scene-light-key"),
    },
    edges: token("--ink"),
    check: token("--accent"), // a connection that is only checked, not made
    kinds: {
      printed: token("--model-printed"),
      cut: token("--model-cut"),
      sheet: token("--model-sheet"),
      purchased: token("--model-purchased"),
      reference: token("--model-reference"),
    },
    joints: { Fixed: token("--joint-fixed"), Revolute: token("--joint-revolute"), Slider: token("--joint-slider") },
  };
}

let palette = readPalette();

/** How much of the selection color is mixed into a selected part's own color (DESIGN.md). */
const SELECTION_TINT = 0.15;
/** The selection outline's width on screen, in CSS pixels (DESIGN.md: 3px). */
const OUTLINE_PX = 3;

/** The selected parts' look: the part's color with a light tint of the selection color. */
function tintedMaterial(material: THREE.MeshStandardMaterial, tint: { value: THREE.Color }): void {
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uTint = tint;
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\nuniform vec3 uTint;`)
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>\n  diffuseColor.rgb = mix(diffuseColor.rgb, uTint, ${SELECTION_TINT.toFixed(2)});`,
      );
  };
  material.customProgramCacheKey = () => "cadder-selected";
}

/** The selection's silhouette: the part's back faces pushed OUTLINE_PX outwards on the screen along
 * their smoothed normals (an inverted hull), so the outline is the same width at any zoom. */
function outlineMaterial(color: string, px: { value: THREE.Vector2 }): THREE.MeshBasicMaterial {
  const material = new THREE.MeshBasicMaterial({ color, side: THREE.BackSide });
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uPx = px;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>\nattribute vec3 smoothNormal;\nuniform vec2 uPx;`)
      .replace(
        "#include <project_vertex>",
        `#include <project_vertex>
  vec2 outDir = (projectionMatrix * vec4(normalize(normalMatrix * smoothNormal), 0.0)).xy;
  if (length(outDir) > 0.0) gl_Position.xy += normalize(outDir) * uPx * gl_Position.w;`,
      );
  };
  material.customProgramCacheKey = () => "cadder-outline";
  return material;
}

/** A copy of a geometry's positions with vertex normals averaged over the faces that share a vertex
 * (the part's own normals are flat, which would tear the hull open at every edge). */
function outlineGeometry(geometry: THREE.BufferGeometry): THREE.BufferGeometry {
  const position = geometry.getAttribute("position") as THREE.BufferAttribute;
  const normal = geometry.getAttribute("normal") as THREE.BufferAttribute;
  const sums = new Map<string, THREE.Vector3>();
  const key = (i: number) =>
    `${Math.round(position.getX(i) * 1000)},${Math.round(position.getY(i) * 1000)},${Math.round(position.getZ(i) * 1000)}`;
  for (let i = 0; i < position.count; i++) {
    const sum = sums.get(key(i)) ?? new THREE.Vector3();
    sums.set(key(i), sum.add(new THREE.Vector3(normal.getX(i), normal.getY(i), normal.getZ(i))));
  }
  const smooth = new Float32Array(position.count * 3);
  for (let i = 0; i < position.count; i++) {
    sums
      .get(key(i))!
      .normalize()
      .toArray(smooth, i * 3);
  }
  const hull = new THREE.BufferGeometry();
  hull.setAttribute("position", position);
  hull.setAttribute("smoothNormal", new THREE.BufferAttribute(smooth, 3));
  return hull;
}

export type Axis = "x" | "y" | "z";

export interface ViewOptions {
  showHandles: boolean;
  showConnections: boolean;
  edges: boolean;
  ghost: boolean;
  isolate: boolean;
  section: { axis: Axis; position: number } | null; // keeps the side below position
}

/** What the view shows, for the server to draw it as a picture (cadder.studio.picture.ViewPicture). */
export interface ViewLook {
  camera: { position: number[]; target: number[]; up: number[]; view_angle: number; target_at: [number, number] };
  size: [number, number]; // CSS pixels
  background: string;
  kinds: Record<PartKind, string>;
  edges: string | null; // their color, if they are shown
  section: { axis: Axis; position: number } | null;
  hidden: string[]; // paths of the parts that aren't drawn
  ghosts: string[]; // paths of the faded parts
}

export interface PickEvent {
  path: string;
  climb: boolean; // the user asked for the parent (alt-click)
}

function matrix4(rows: Matrix): THREE.Matrix4 {
  const m = new THREE.Matrix4();
  m.set(
    rows[0][0],
    rows[0][1],
    rows[0][2],
    rows[0][3],
    rows[1][0],
    rows[1][1],
    rows[1][2],
    rows[1][3],
    rows[2][0],
    rows[2][1],
    rows[2][2],
    rows[2][3],
    0,
    0,
    0,
    1,
  );
  return m;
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
    palette = readPalette();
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
    const parts = [...walkParts(data.root)];
    let loaded = 0;
    this.onProgress(0, parts.length);
    const pending: Promise<void>[] = [];
    for (const node of parts) {
      const mesh = new THREE.Mesh(new THREE.BufferGeometry(), this.materials.normal);
      mesh.matrixAutoUpdate = false;
      mesh.matrix.copy(matrix4(node.placement));
      mesh.userData.path = node.path;
      this.model.add(mesh);
      this.meshes.set(node.path, mesh);
      const kind = data.parts[node.part!]?.kind ?? "purchased";
      const base = node.color ?? null;
      pending.push(
        this.geometry(node.part!, base, palette.kinds[kind]).then((geometry) => {
          mesh.geometry = geometry;
          this.applyEdges(mesh);
          this.onProgress(++loaded, parts.length);
        }),
      );
    }
    void Promise.allSettled(pending).then(() => {
      if (this.data === data) {
        this.onLoaded(data);
      }
    });
    this.applyStyles();
    this.updateOverlay();
    if (fit || !sameScene || !this.fitted) {
      this.fitted = false;
      void Promise.allSettled(pending).then(() => {
        if (this.data === data && !this.fitted) {
          this.fit();
          this.fitted = true;
        }
      });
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

  /** What the view shows now. The selection's marks (tint, outline, handles, connections) are not in it. */
  look(): ViewLook {
    const [left, right, top] = this.insets;
    const { clientWidth: width, clientHeight: height } = this.host;
    const meshes = [...this.meshes];
    return {
      camera: {
        position: this.camera.position.toArray(),
        target: this.controls.target.toArray(),
        up: this.camera.up.toArray(),
        view_angle: this.camera.fov,
        target_at: [(left - right) / width, -top / height], // as applyView() shifts it
      },
      size: [width, height],
      background: palette.viewport,
      kinds: palette.kinds,
      edges: this.options.edges ? palette.edges : null,
      section: this.options.section,
      hidden: meshes.filter(([, mesh]) => !mesh.visible).map(([path]) => path),
      ghosts: meshes.filter(([, mesh]) => mesh.material === this.materials.ghost).map(([path]) => path),
    };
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
    const box = new THREE.Box3();
    for (const mesh of this.selectedMeshes()) {
      if (mesh.visible) {
        box.expandByObject(mesh);
      }
    }
    if (box.isEmpty()) {
      for (const mesh of this.meshes.values()) {
        if (mesh.visible) {
          box.expandByObject(mesh);
        }
      }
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
    if (node && [...walkParts(node)].every((part) => this.hidden.has(part.path))) {
      // nothing to mark
      return;
    }
    const size = this.markerSize();
    if (this.options.showConnections && node && (this.selection !== "" || node.kind === "part")) {
      for (const connection of data.connections) {
        if (touches(connection, this.selection)) {
          this.overlay.add(connectionMarker(connection, size));
        }
      }
    }
    if (this.options.showHandles && node?.kind === "part" && node.part) {
      const placement = matrix4(node.placement);
      void this.handlesFor(node.part).then((handles) => {
        if (current !== this.overlayToken) {
          return;
        }
        for (const found of handles) {
          this.overlay.add(handleMarker(found, placement, size));
        }
      });
    }
  }

  private markerSize(): number {
    const node = this.data ? findNode(this.data.root, this.selection) : null;
    const box = new THREE.Box3();
    if (node) {
      for (const mesh of this.selectedMeshes()) {
        box.expandByObject(mesh);
      }
    }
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

/** Flat-shaded geometry with each triangle's color: its own, else ``color`` (the instance's),
 * else ``fallback``; an instance color paints the whole part, as in cadder's renders. */
function buildGeometry(mesh: MeshData, color: string | null, fallback: string): THREE.BufferGeometry {
  const triangles = mesh.indices.length / 3;
  const positions = new Float32Array(triangles * 9);
  const colors = new Float32Array(triangles * 9);
  const base = new THREE.Color(color ?? fallback);
  const shades: THREE.Color[] = [];
  for (let i = 0; i < mesh.palette.length / 4; i++) {
    const r = mesh.palette[i * 4];
    shades.push(color !== null || r < 0 ? base : new THREE.Color(r, mesh.palette[i * 4 + 1], mesh.palette[i * 4 + 2]));
  }
  for (let t = 0; t < triangles; t++) {
    const shade = shades[mesh.faceColors[t]] ?? base;
    for (let k = 0; k < 3; k++) {
      const v = mesh.indices[t * 3 + k];
      positions.set(mesh.positions.subarray(v * 3, v * 3 + 3), (t * 3 + k) * 3);
      colors.set([shade.r, shade.g, shade.b], (t * 3 + k) * 3);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  geometry.computeVertexNormals();
  geometry.computeBoundingSphere();
  return geometry;
}

function* walkParts(node: NodeData): Generator<NodeData> {
  if (node.kind === "part" && node.part) {
    yield node;
  }
  for (const child of node.children ?? []) {
    yield* walkParts(child);
  }
}

function findNode(root: NodeData, path: string): NodeData | null {
  if (root.path === path) {
    return root;
  }
  for (const child of root.children ?? []) {
    if (path === child.path || path.startsWith(child.path + "/")) {
      return findNode(child, path);
    }
  }
  return null;
}

/** Whether a connection involves the node at ``path`` (or a node inside it). */
function touches(connection: ConnectionData, path: string): boolean {
  const inside = (other: string) => other === path || other.startsWith(path + "/");
  return path === "" ? connection.assembly === "" : inside(connection.own.path) || inside(connection.target.path);
}

function label(text: string, className: string): CSS2DObject {
  const element = document.createElement("div");
  element.className = className;
  element.textContent = text;
  return new CSS2DObject(element);
}

function removeLabels(object: THREE.Object3D): void {
  object.traverse((child) => {
    if (child instanceof CSS2DObject) {
      child.element.remove();
    }
  });
}

/** A handle as an RGB axis triad (z: the face's outward normal), with its name. */
function handleMarker(found: HandleData, placement: THREE.Matrix4, size: number): THREE.Object3D {
  const group = new THREE.Group();
  group.matrixAutoUpdate = false;
  group.matrix.copy(placement).multiply(matrix4(found.matrix));
  const axes = new THREE.AxesHelper(size * 0.5);
  (axes.material as THREE.Material).depthTest = false;
  axes.renderOrder = 10;
  group.add(axes);
  const tag = label(found.name, "handle-label");
  tag.position.set(0, 0, size * 0.55);
  group.add(tag);
  return group;
}

/** A connection: its target handle's frame, a line to the own handle when they are apart, and
 * the joint's free motion (an arrow along a slider, a ring round a revolute's axis). */
function connectionMarker(connection: ConnectionData, size: number): THREE.Object3D {
  const color = connection.check ? palette.check : (palette.joints[connection.joint.type] ?? palette.joints.Fixed);
  const group = new THREE.Group();
  const target = matrix4(connection.target_frame);
  const own = matrix4(connection.own_frame);
  const a = new THREE.Vector3().setFromMatrixPosition(target);
  const b = new THREE.Vector3().setFromMatrixPosition(own);
  const material = new THREE.LineBasicMaterial({ color, depthTest: false });
  if (a.distanceTo(b) > 1e-3) {
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([a, b]), material);
    line.renderOrder = 11;
    group.add(line);
  }
  const dot = new THREE.Mesh(
    new THREE.SphereGeometry(size * 0.06, 12, 8),
    new THREE.MeshBasicMaterial({ color, depthTest: false }),
  );
  dot.position.copy(a);
  dot.renderOrder = 11;
  group.add(dot);
  const z = new THREE.Vector3().setFromMatrixColumn(target, 2).normalize();
  if (connection.joint.type === "Slider") {
    const arrow = new THREE.ArrowHelper(z.clone().negate(), a, size, color, size * 0.25, size * 0.12);
    arrow.renderOrder = 11;
    group.add(arrow);
  } else if (connection.joint.type === "Revolute") {
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(size * 0.35, size * 0.02, 6, 32),
      new THREE.MeshBasicMaterial({ color, depthTest: false }),
    );
    ring.position.copy(a);
    ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), z);
    ring.renderOrder = 11;
    group.add(ring);
  }
  const tag = label(`${connection.joint.type}${connection.check ? " (check)" : ""}`, "connection-label");
  tag.position.copy(a);
  group.add(tag);
  return group;
}
