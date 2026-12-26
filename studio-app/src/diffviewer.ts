// The Changes tab's 3D view: one part, or an assembly's instances, in two revisions. Modes:
// changes (added and removed material on a ghost of the rest), overlay (before and after,
// translucent), swipe (before left of a split, after right), before, after; a
// section plane that colors the cut solid's inside.
//
// Each mode draws in passes (three.js layers), the depth cleared between them, so a pass is
// drawn over the ones before it. A translucent mesh gets a depth pre-pass first: only its
// nearest surface shows, not the layers of everything behind it.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { ViewHelper } from "three/addons/helpers/ViewHelper.js";
import type { Axis } from "./dock";
import { onThemeChange, token } from "./theme";

export type DiffMode = "changes" | "overlay" | "swipe" | "before" | "after";
export type View = "iso" | "front" | "back" | "left" | "right" | "top" | "bottom";

/** A part, or an assembly instance, in the two revisions (triangles: 9 floats each). */
export interface DiffItem {
  id: number;
  status: string; // changed/modified, moved, added, removed, unchanged
  printed: boolean;
  A: Float32Array | null; // before (an unchanged instance has only B)
  B: Float32Array | null; // after
  Add: Float32Array | null; // the material only after has
  Rem: Float32Array | null; // the material only before had
}

export interface DiffViewOptions {
  mode: DiffMode;
  opacity: number; // overlay, and the ghost behind the changes
  split: number; // swipe: where before ends, 0..1 of the width
  focus: number | null; // the one item whose change to show (others: context)
  hardware: boolean; // draw unchanged hardware (not printed) as context too
  section: { axis: Axis; position: number; flip: boolean } | null; // keeps the side below position
}

/** The diff's colors, read from the design tokens (--diff-*, --model-*, --viewport): they follow
 * the theme (themeChanged). Overlay: only-before is removed, only-after is added; the modified color is for changed items. */
interface Colors {
  viewport: string;
  ghost: string; // unchanged parts, ghosted
  solid: string; // swipe, before, after: geometry only, no part colors
  lightSky: string;
  lightGround: string;
  lightKey: string;
  before: string; // overlay: what exists only before
  after: string; // and only after
  modified: string;
  added: string;
  removed: string;
  beforeEdge: string; // overlay: the edge lines of each state, in the chip colors
  afterEdge: string;
}

function readColors(): Colors {
  // 3D meshes: the model-diff tokens (the --diff-* ones are for chips and text)
  return {
    viewport: token("--viewport"),
    ghost: token("--diff-context"),
    solid: token("--diff-solid"),
    lightSky: token("--scene-light-sky"),
    lightGround: token("--scene-light-ground"),
    lightKey: token("--scene-light-key"),
    before: token("--diff-removed"),
    after: token("--model-diff-added"),
    modified: token("--model-diff-modified"),
    added: token("--model-diff-added"),
    removed: token("--diff-removed"),
    beforeEdge: token("--diff-removed"),
    afterEdge: token("--diff-added"),
  };
}

let COLORS = readColors();

const VIEWS: Record<View, [number, number, number]> = {
  iso: [0.51, -0.65, 0.56],
  front: [0, -1, 0],
  back: [0, 1, 0],
  left: [-1, 0, 0],
  right: [1, 0, 0],
  top: [0, -0.001, 1],
  bottom: [0, -0.001, -1],
};

type Pass = number; // a three.js layer

const PART_GHOST = 0.22; // the opacity of a part's unchanged material

/** How a shape is drawn. */
interface Look {
  color: string;
  opacity?: number; // default: 1, opaque
  onTop?: boolean; // drawn over what lies at the same depth
  edges?: string; // the color of its edge lines; none: not drawn
}

/** An item's shape before and after; an unchanged one has only one of the two. */
function beforeOf(item: DiffItem): Float32Array | null {
  return item.A ?? (item.status === "unchanged" ? item.B : null);
}
function afterOf(item: DiffItem): Float32Array | null {
  return item.B ?? (item.status === "unchanged" ? item.A : null);
}

export class DiffViewer {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
  private readonly controls: OrbitControls;
  private readonly helper: ViewHelper;
  private readonly clock = new THREE.Clock();
  private readonly content = new THREE.Group();
  private readonly clip = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
  private readonly geometries = new WeakMap<Float32Array, THREE.BufferGeometry>();
  private insets: [number, number, number] = [0, 0, 0]; // covered at the left, right and top
  private axis = { x: 0, y: 0, size: 64, visible: true };
  private materials: THREE.Material[] = [];
  private edgeGeometries: THREE.BufferGeometry[] = [];
  private passes: Pass[] = [];
  private swipe = false;
  private items: DiffItem[] = [];
  private assembly = false;
  private options: DiffViewOptions = {
    mode: "changes",
    opacity: 0.45,
    split: 0.5,
    focus: null,
    hardware: false,
    section: null,
  };
  private down: { x: number; y: number } | null = null;
  onPick: (id: number | null) => void = () => {};

  constructor(private readonly host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(window.devicePixelRatio);
    this.renderer.localClippingEnabled = true;
    this.renderer.autoClear = false;
    this.renderer.setClearColor(COLORS.viewport);
    this.renderer.domElement.setAttribute("role", "img");
    this.renderer.domElement.setAttribute("aria-label", "3D view of the changes between the two revisions");
    host.appendChild(this.renderer.domElement);

    this.camera.up.set(0, 0, 1);
    this.camera.position.set(300, -400, 300);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.helper = new ViewHelper(this.camera, this.renderer.domElement);
    this.helper.center = this.controls.target;

    const sky = new THREE.HemisphereLight(COLORS.lightSky, COLORS.lightGround, 1.6);
    const sun = new THREE.DirectionalLight(COLORS.lightKey, 1.6);
    sun.position.set(0.4, -0.6, 1);
    for (const light of [sky, sun]) {
      light.layers.enableAll();
    }
    this.camera.add(sun);
    this.scene.add(sky, this.camera, this.content);

    const canvas = this.renderer.domElement;
    canvas.addEventListener("pointerdown", (e) => (this.down = { x: e.clientX, y: e.clientY }));
    canvas.addEventListener("pointerup", (e) => this.pointerUp(e));
    new ResizeObserver(() => this.resize()).observe(host);
    this.resize();
    this.renderer.setAnimationLoop(() => this.render());
    onThemeChange(() => {
      COLORS = readColors();
      this.renderer.setClearColor(COLORS.viewport);
      sky.color.set(COLORS.lightSky);
      sky.groundColor.set(COLORS.lightGround);
      sun.color.set(COLORS.lightKey);
      this.build();
    });
  }

  /** Show items: one part (``assembly`` false) or an assembly's instances. */
  setItems(items: DiffItem[], assembly: boolean, fit = true): void {
    this.items = items;
    this.assembly = assembly;
    this.build();
    if (fit) {
      this.fit(true);
    }
  }

  setOptions(options: Partial<DiffViewOptions>): void {
    const before = this.options;
    this.options = { ...before, ...options };
    const rebuild = (["mode", "opacity", "focus", "hardware"] as const).some(
      (key) => before[key] !== this.options[key],
    );
    if (rebuild) {
      this.build();
    } else {
      this.applySection();
    }
  }

  /** The bounding box of everything shown. */
  bounds(): THREE.Box3 {
    return boxOf(this.items.flatMap((item) => [item.A, item.B]));
  }

  /** Frame everything, or (``change``) the changed material and items. */
  /** The free area of the view: pixels at its left and right edges covered by floating panels.
   * The camera frames and centers the model in the rest. */
  setInsets(left: number, right: number, top = 0): void {
    this.insets = [left, right, top];
    this.applyView();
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

  fit(change = false): void {
    let box = new THREE.Box3();
    if (change) {
      const changed = this.items.filter((item) =>
        this.options.focus !== null ? item.id === this.options.focus : item.status !== "unchanged",
      );
      const material = changed.flatMap((item) => (item.Add || item.Rem ? [item.Add, item.Rem] : [item.A, item.B]));
      box = boxOf(this.assembly ? changed.flatMap((item) => [item.A, item.B]) : material);
    }
    if (box.isEmpty()) {
      box = this.bounds();
    }
    if (box.isEmpty()) {
      return;
    }
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const halfFov = Math.atan(
      Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2)) * Math.min(1, this.freeAspect()),
    );
    const distance = (Math.max(sphere.radius, 1) / Math.sin(halfFov)) * 1.1;
    const direction = this.camera.position.clone().sub(this.controls.target).normalize();
    if (direction.lengthSq() === 0) {
      direction.set(...VIEWS.iso).normalize();
    }
    this.controls.target.copy(sphere.center);
    this.camera.position.copy(sphere.center).addScaledVector(direction, distance);
    this.camera.near = distance / 100;
    this.camera.far = distance * 100;
    this.camera.updateProjectionMatrix();
  }

  /** Look from a side, keeping the distance. */
  view(view: View): void {
    const distance = this.camera.position.distanceTo(this.controls.target);
    this.camera.position
      .copy(this.controls.target)
      .addScaledVector(new THREE.Vector3(...VIEWS[view]).normalize(), distance);
  }

  // ---- building the passes

  private build(): void {
    this.content.clear();
    for (const material of this.materials) {
      material.dispose();
    }
    this.materials = [];
    for (const edges of this.edgeGeometries) {
      edges.dispose();
    }
    this.edgeGeometries = [];
    const { mode } = this.options;
    this.swipe = mode === "swipe";
    this.passes = mode === "before" || mode === "after" ? [1] : [1, 2];
    for (const item of this.items) {
      this.addItem(item, mode);
    }
    this.applySection();
  }

  private addItem(item: DiffItem, mode: DiffMode): void {
    const solid = { color: COLORS.solid };
    switch (mode) {
      case "before":
        this.add(beforeOf(item), item.id, 1, solid);
        break;
      case "after":
        this.add(afterOf(item), item.id, 1, solid);
        break;
      case "swipe":
        this.add(beforeOf(item), item.id, 1, solid);
        this.add(afterOf(item), item.id, 2, solid);
        break;
      case "overlay":
        this.addOverlay(item);
        break;
      case "changes":
        this.addInContext(item);
        break;
    }
  }

  /** Before and after, translucent: only before is removed, only after added; what is identical in both is neutral
   * and drawn once. */
  private addOverlay(item: DiffItem): void {
    const { opacity } = this.options;
    if (item.status === "unchanged") {
      this.add(afterOf(item), item.id, 1, { color: COLORS.ghost, opacity });
    } else {
      this.add(beforeOf(item), item.id, 1, { color: COLORS.before, opacity, edges: COLORS.beforeEdge });
      this.add(afterOf(item), item.id, 2, { color: COLORS.after, opacity, edges: COLORS.afterEdge });
    }
  }

  /** An item's change, or the item as faint context: unchanged, or out of focus. */
  private addInContext(item: DiffItem): void {
    const { focus, hardware, opacity } = this.options;
    const changed = item.status !== "unchanged";
    if (changed && (focus === null || item.id === focus)) {
      this.addChange(item);
    } else if (changed || !this.assembly || item.printed || hardware) {
      const faint = this.assembly ? opacity * 0.4 : PART_GHOST;
      this.add(item.B ?? item.A, item.id, 1, { color: COLORS.ghost, opacity: faint });
    }
  }

  /** An item's change, drawn on top of the context. */
  private addChange(item: DiffItem): void {
    const id = item.id;
    const { removed, added, modified } = COLORS;
    const marked = Boolean(item.Add || item.Rem);
    if (item.status === "removed") {
      this.add(item.A, id, 2, { color: removed });
    } else if (item.status === "added") {
      this.add(item.B, id, 2, { color: added });
    } else if (item.status === "moved") {
      this.add(item.A, id, 2, { color: removed, opacity: 0.3 });
      this.add(item.B, id, 2, { color: modified });
    } else if (this.assembly || !marked) {
      // the new shape, its added and removed material marked
      this.add(item.B, id, 2, { color: modified, opacity: marked ? 0.9 : 1 });
      this.add(item.Rem, id, 2, { color: removed, onTop: true });
      this.add(item.Add, id, 2, { color: added, onTop: true });
    } else {
      // a part: just the material that changed, the rest is the ghost
      this.add(item.B ?? item.A, id, 1, { color: COLORS.ghost, opacity: PART_GHOST });
      this.add(item.Rem, id, 2, { color: removed });
      this.add(item.Add, id, 2, { color: added });
    }
  }

  private add(
    tris: Float32Array | null,
    id: number,
    pass: Pass,
    { color, opacity = 1, onTop = false, edges }: Look,
  ): void {
    if (!tris || tris.length === 0) {
      return;
    }
    const geometry = this.geometry(tris);
    const translucent = opacity < 1;
    const material = new THREE.MeshStandardMaterial({
      color,
      metalness: 0.05,
      roughness: 0.75,
      side: THREE.DoubleSide,
      transparent: translucent,
      opacity,
      depthWrite: !translucent,
      depthFunc: THREE.LessEqualDepth,
      polygonOffset: onTop,
      polygonOffsetFactor: onTop ? -1 : 0,
      polygonOffsetUnits: onTop ? -4 : 0,
    });
    // the inside of a cut solid: flat and darker
    material.onBeforeCompile = (shader) => {
      shader.fragmentShader = shader.fragmentShader.replace(
        "#include <dithering_fragment>",
        "#include <dithering_fragment>\n  if (!gl_FrontFacing) gl_FragColor.rgb = diffuseColor.rgb * 0.5;",
      );
    };
    material.customProgramCacheKey = () => "cadder-diff-cap";
    this.materials.push(material);
    const mesh = new THREE.Mesh(geometry, material);
    mesh.layers.set(pass);
    mesh.userData.item = id;
    this.content.add(mesh);
    if (edges) {
      // overlay: full-color edge lines keep each state identifiable where they overlap
      const lines = new THREE.LineSegments(this.edges(geometry), new THREE.LineBasicMaterial({ color: edges }));
      this.materials.push(lines.material);
      lines.layers.set(pass);
      lines.raycast = () => {};
      this.content.add(lines);
    }
    if (translucent) {
      // the depth pre-pass: opaque, so it is drawn before every translucent mesh of the pass
      const depth = new THREE.MeshBasicMaterial({ colorWrite: false, side: THREE.DoubleSide });
      this.materials.push(depth);
      const prepass = new THREE.Mesh(geometry, depth);
      prepass.layers.set(pass);
      prepass.raycast = () => {};
      this.content.add(prepass);
    }
  }

  private edges(geometry: THREE.BufferGeometry): THREE.EdgesGeometry {
    const edges = new THREE.EdgesGeometry(geometry, 30);
    this.edgeGeometries.push(edges);
    return edges;
  }

  private geometry(tris: Float32Array): THREE.BufferGeometry {
    let geometry = this.geometries.get(tris);
    if (!geometry) {
      geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(tris, 3));
      geometry.computeVertexNormals();
      geometry.computeBoundingSphere();
      this.geometries.set(tris, geometry);
    }
    return geometry;
  }

  private applySection(): void {
    const section = this.options.section;
    if (section) {
      const sign = section.flip ? -1 : 1;
      this.clip.normal.set(0, 0, 0)[section.axis] = -sign;
      this.clip.constant = sign * section.position;
    }
    const planes = section ? [this.clip] : [];
    for (const material of this.materials) {
      if (material.clippingPlanes?.length !== planes.length) {
        material.clippingPlanes = planes;
        material.needsUpdate = true;
      }
    }
  }

  // ---- drawing and input

  private resize(): void {
    const { clientWidth: width, clientHeight: height } = this.host;
    if (!width || !height) {
      return;
    }
    this.renderer.setSize(width, height);
    this.camera.aspect = width / height;
    this.applyView();
  }

  private render(): void {
    const width = this.host.clientWidth;
    const height = this.host.clientHeight;
    if (!width || !height) {
      return;
    }
    const delta = this.clock.getDelta();
    if (this.helper.animating) {
      this.helper.update(delta);
    }
    this.controls.update();
    const renderer = this.renderer;
    renderer.setScissorTest(false);
    renderer.clear();
    for (const [index, pass] of this.passes.entries()) {
      if (this.swipe) {
        const split = Math.round(this.options.split * width);
        renderer.setScissorTest(true);
        if (index === 0) {
          renderer.setScissor(0, 0, split, height);
        } else {
          renderer.setScissor(split, 0, width - split, height);
        }
      } else if (index > 0) {
        renderer.clearDepth();
      }
      this.camera.layers.set(pass);
      renderer.render(this.scene, this.camera);
    }
    renderer.setScissorTest(false);
    this.camera.layers.set(0);
    if (this.axis.visible) {
      this.helper.render(renderer);
    }
  }

  private pointerUp(event: PointerEvent): void {
    const down = this.down;
    this.down = null;
    if (!down || Math.hypot(event.clientX - down.x, event.clientY - down.y) > 4) {
      return;
    }
    if (this.axis.visible && this.helper.handleClick(event)) {
      return;
    }
    const rect = this.renderer.domElement.getBoundingClientRect();
    const pointer = new THREE.Vector2(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      -((event.clientY - rect.top) / rect.height) * 2 + 1,
    );
    const raycaster = new THREE.Raycaster();
    raycaster.layers.enableAll();
    raycaster.setFromCamera(pointer, this.camera);
    const section = this.options.section;
    const hits = raycaster
      .intersectObjects(this.content.children, false)
      .filter((hit) => !section || this.clip.distanceToPoint(hit.point) >= 0);
    const item: unknown = hits[0]?.object.userData.item;
    this.onPick(typeof item === "number" ? item : null);
  }
}

function boxOf(arrays: (Float32Array | null)[]): THREE.Box3 {
  const box = new THREE.Box3();
  const point = new THREE.Vector3();
  for (const array of arrays) {
    if (!array) {
      continue;
    }
    for (let i = 0; i < array.length; i += 3) {
      box.expandByPoint(point.fromArray(array, i));
    }
  }
  return box;
}
