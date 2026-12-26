// A scene's tree of nodes: walking it, finding nodes by their paths, and the scene of a single part.

import type { Matrix, NodeData, PartInfo, PartNode, SceneData } from "./api";

/** A part shown on its own: a scene of one node at the origin. */
export function partScene(info: PartInfo): SceneData {
  const identity: Matrix = [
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

export function childrenOf(node: NodeData): NodeData[] {
  return node.kind === "assembly" ? node.children : [];
}

export function* walk(node: NodeData): Generator<NodeData> {
  yield node;
  for (const child of childrenOf(node)) {
    yield* walk(child);
  }
}

/** The parts in a node (itself, if it is one). */
export function partNodes(node: NodeData): PartNode[] {
  return [...walk(node)].filter((n) => n.kind === "part");
}

/** The paths of the parts in a node. */
export function partPaths(node: NodeData): string[] {
  return partNodes(node).map((n) => n.path);
}

/** The parent path of a node ("" for the root's children). */
export function parentPath(path: string): string {
  const at = path.lastIndexOf("/");
  return at < 0 ? "" : path.slice(0, at);
}

/** The node at a path ("" is the root). */
export function findNode(root: NodeData, path: string): NodeData | null {
  if (root.path === path) {
    return root;
  }
  for (const child of childrenOf(root)) {
    if (path === child.path || path.startsWith(child.path + "/")) {
      return findNode(child, path);
    }
  }
  return null;
}
