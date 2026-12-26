// What the 3D view draws over the parts: handles and connections, with their labels (viewer.ts).

import * as THREE from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import type { ConnectionData, HandleData, Matrix } from "./api";
import { palette } from "./materials";

export function matrix4(rows: Matrix): THREE.Matrix4 {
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

/** Whether a connection involves the node at ``path`` (or a node inside it). */
export function touches(connection: ConnectionData, path: string): boolean {
  if (path === "") {
    return connection.assembly === "";
  }
  return [connection.own.path, connection.target.path].some((end) => end === path || end.startsWith(path + "/"));
}

function label(text: string, className: string): CSS2DObject {
  const element = document.createElement("div");
  element.className = className;
  element.textContent = text;
  return new CSS2DObject(element);
}

export function removeLabels(object: THREE.Object3D): void {
  object.traverse((child) => {
    if (child instanceof CSS2DObject) {
      child.element.remove();
    }
  });
}

/** A handle as an RGB axis triad (z: the face's outward normal), with its name. */
export function handleMarker(found: HandleData, placement: THREE.Matrix4, size: number): THREE.Object3D {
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
export function connectionMarker(connection: ConnectionData, size: number): THREE.Object3D {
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
