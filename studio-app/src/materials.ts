// The 3D view's colors, materials and geometry (viewer.ts).

import * as THREE from "three";
import type { MeshData, PartKind } from "./api";
import { token } from "./theme";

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

/** The colors in use. */
export const palette = readPalette();

/** Read the colors again (the theme changed). */
export function refreshPalette(): void {
  Object.assign(palette, readPalette());
}

/** How much of the selection color is mixed into a selected part's own color (DESIGN.md). */
const SELECTION_TINT = 0.15;
/** The selection outline's width on screen, in CSS pixels (DESIGN.md: 3px). */
export const OUTLINE_PX = 3;

type Shader = THREE.WebGLProgramParametersWithUniforms;

function tintShader(shader: Shader, tint: { value: THREE.Color }): void {
  shader.uniforms.uTint = tint;
  shader.fragmentShader = shader.fragmentShader
    .replace("#include <common>", `#include <common>\nuniform vec3 uTint;`)
    .replace(
      "#include <color_fragment>",
      `#include <color_fragment>\n  diffuseColor.rgb = mix(diffuseColor.rgb, uTint, ${SELECTION_TINT.toFixed(2)});`,
    );
}

/** The selected parts' look: the part's color with a light tint of the selection color. */
export function tintedMaterial(material: THREE.MeshStandardMaterial, tint: { value: THREE.Color }): void {
  material.onBeforeCompile = (shader) => tintShader(shader, tint);
  material.customProgramCacheKey = () => "cadder-selected";
}

function outlineShader(shader: Shader, px: { value: THREE.Vector2 }): void {
  shader.uniforms.uPx = px;
  shader.vertexShader = shader.vertexShader
    .replace("#include <common>", `#include <common>\nattribute vec3 smoothNormal;\nuniform vec2 uPx;`)
    .replace(
      "#include <project_vertex>",
      `#include <project_vertex>
  vec2 outDir = (projectionMatrix * vec4(normalize(normalMatrix * smoothNormal), 0.0)).xy;
  if (length(outDir) > 0.0) gl_Position.xy += normalize(outDir) * uPx * gl_Position.w;`,
    );
}

/** The selection's silhouette: the part's back faces pushed OUTLINE_PX outwards on the screen along
 * their smoothed normals (an inverted hull), so the outline is the same width at any zoom. */
export function outlineMaterial(color: string, px: { value: THREE.Vector2 }): THREE.MeshBasicMaterial {
  const material = new THREE.MeshBasicMaterial({ color, side: THREE.BackSide });
  material.onBeforeCompile = (shader) => outlineShader(shader, px);
  material.customProgramCacheKey = () => "cadder-outline";
  return material;
}

/** A copy of a geometry's positions with vertex normals averaged over the faces that share a vertex
 * (the part's own normals are flat, which would tear the hull open at every edge). */
export function outlineGeometry(geometry: THREE.BufferGeometry): THREE.BufferGeometry {
  const position = geometry.getAttribute("position") as THREE.BufferAttribute;
  const normal = geometry.getAttribute("normal") as THREE.BufferAttribute;
  const sums = new Map<string, THREE.Vector3>();
  function key(i: number): string {
    return [position.getX(i), position.getY(i), position.getZ(i)].map((x) => Math.round(x * 1000)).join();
  }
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

/** Flat-shaded geometry with each triangle's color: its own, else ``color`` (the instance's),
 * else ``fallback``; an instance color paints the whole part, as in cadder's renders. */
export function buildGeometry(mesh: MeshData, color: string | null, fallback: string): THREE.BufferGeometry {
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
