// The left panel: the project's assemblies, each listed once in the tree of the top-level one that
// holds it (the one shown expanded into its scene's nodes), and parts.

import { html, nothing, type TemplateResult } from "lit";
import type { AssemblyTreeData, NodeData, ProjectData } from "./api";
import { childrenOf } from "./scene";
import type { Store } from "./store";
import { changeBadge, icon } from "./ui";

/** The key that is held for "show only": on a Mac, Ctrl+click opens the context menu instead. */
const MODIFIER = /Mac|iP(hone|ad)/.test(navigator.platform) ? "Cmd" : "Ctrl";

/** Statuses to mark items with (the Changes tab's diff); null: unmarked. */
export interface Badges {
  part(name: string): string | null;
  assembly(name: string): string | null;
  node(path: string): string | null; // in the assembly shown; "inside": a change below it
}

function badge(status: string | null): TemplateResult | typeof nothing {
  if (!status) {
    return nothing;
  }
  if (status === "inside") {
    return html`<span class="badge-dot" title="changes inside"></span>`;
  }
  return html` ${changeBadge(status)}`;
}

export interface TreeState {
  query: string;
  expanded: Set<string>; // node paths the user expanded ("" is the assembly itself)
}

/** The button that hides a node's parts in the 3D view or shows them again; with Cmd or Ctrl, shows only
 * them or goes back. Not a tab stop: H and Shift+H on the row do the same (main.ts). The tree doesn't
 * see the click, so it doesn't select the row. */
function eye(node: NodeData, store: Store): TemplateResult {
  const text = store.visibility(node) === "hidden" ? "Show" : "Hide";
  const only = store.isOnlyShown(node) ? "show the others again" : "show only this";
  return html`<button
    type="button"
    class="row-eye"
    tabindex="-1"
    aria-label="${text} ${node.name}"
    title="${text} in the 3D view (H); ${MODIFIER}+click: ${only} (Shift+H)"
    @mousedown=${(e: Event) => e.preventDefault() /* the focus stays where it is */}
    @click=${(e: MouseEvent) => {
      e.stopPropagation();
      if (e.metaKey || e.ctrlKey) {
        store.toggleOnly(node);
      } else {
        store.toggleHidden(node);
      }
    }}
  >
    ${icon(text === "Show" ? "eye-off" : "eye")}
  </button>`;
}

/** The tree items for the project. */
export function renderTree(store: Store, state: TreeState, badges?: Badges): TemplateResult {
  const project = store.project;
  if (!project) {
    return html``;
  }
  const view = store.view;
  const query = state.query.trim().toLowerCase();
  const shown = view.type === "assembly" ? findShown(project.assembly_trees, view.name) : null;
  const context: Context = { store, state, query, shown, badges };
  return html`
    <wa-tree class="tree" selection="single">
      <wa-tree-item expanded data-group>
        <span class="group">Assemblies</span>
        ${project.assembly_trees.map((tree) => renderAssembly(tree, tree.assembly, context))}
      </wa-tree-item>
      <wa-tree-item data-group .expanded=${view.type === "part"}>
        <span class="group">Parts</span>
        ${project.parts
          .filter((part) => store.settings.listHardware || part.kind !== "purchased")
          .filter((part) => !query || part.name.toLowerCase().includes(query))
          .map((part) => renderPartItem(part, view.type === "part" && view.id === part.id, badges))}
      </wa-tree-item>
    </wa-tree>
  `;
}

function renderPartItem(part: ProjectData["parts"][number], selected: boolean, badges?: Badges): TemplateResult {
  return html`
    <wa-tree-item data-part=${part.id} .selected=${selected} title=${part.description}>
      <span class="node part ${part.kind}">${part.name}</span>${badge(badges?.part(part.name) ?? null)}
    </wa-tree-item>
  `;
}

/** Where the assembly shown is in the trees: its first instance (a top-level assembly is shown at
 * its own top), so that each assembly is listed once. */
interface Shown {
  top: string;
  path: string;
}

interface Context {
  store: Store;
  state: TreeState;
  query: string;
  shown: Shown | null;
  badges?: Badges;
}

function findShown(trees: AssemblyTreeData[], name: string): Shown | null {
  const top = trees.find((tree) => tree.assembly === name);
  if (top) {
    return { top: name, path: "" };
  }
  for (const tree of trees) {
    const stack = [...tree.children];
    for (let node = stack.shift(); node; node = stack.shift()) {
      if (node.assembly === name) {
        return { top: tree.assembly, path: node.path };
      }
      stack.unshift(...node.children);
    }
  }
  return null;
}

/** An assembly in a tree of assemblies: the one shown expands into its scene's nodes; picking
 * another shows its top-level assembly, with the sub-assembly selected. */
function renderAssembly(node: AssemblyTreeData, top: string, context: Context): TemplateResult {
  const { store, shown, badges } = context;
  const place = placeOf(node, top, shown);
  const isShown = place === "shown";
  const scene = isShown ? shownScene(store) : null;
  const row = scene ? sceneRow(scene, store) : NO_SCENE;
  const nested = node.path !== "" && !isShown; // listed under its top-level assembly, which shows it
  return html`
    <wa-tree-item
      data-assembly=${nested ? top : node.assembly}
      data-subpath=${nested ? node.path : nothing}
      data-node=${row.path}
      data-visibility=${row.visibility}
      aria-keyshortcuts=${row.keys}
      .selected=${isShown && store.selection === ""}
      .expanded=${place !== "elsewhere"}
      title=${node.description}
    >
      <span class="node assembly">${assemblyLabel(node)}</span
      >${nested ? nothing : badge(badges?.assembly(node.assembly) ?? null)}${row.eye}
      ${scene ? renderNodes(scene, context) : node.children.map((child) => renderAssembly(child, top, context))}
    </wa-tree-item>
  `;
}

/** Where an assembly of the tree `top` is: the one shown, one that holds it, or neither. */
function placeOf(node: AssemblyTreeData, top: string, shown: Shown | null): "shown" | "above" | "elsewhere" {
  if (shown?.top !== top) {
    return "elsewhere";
  }
  if (shown.path === node.path) {
    return "shown";
  }
  return node.path === "" || shown.path.startsWith(node.path + "/") ? "above" : "elsewhere";
}

/** What the row of the assembly shown has more than the others, once its scene is there. */
function sceneRow(scene: NodeData, store: Store): Record<keyof typeof NO_SCENE, unknown> {
  return { path: scene.path, visibility: store.visibility(scene), keys: "H Shift+H", eye: eye(scene, store) };
}
const NO_SCENE = { path: nothing, visibility: nothing, keys: nothing, eye: nothing };

function assemblyLabel(node: AssemblyTreeData): TemplateResult | string {
  return node.path ? nodeLabel(node.name, node.assembly) : node.name;
}

/** The root of the assembly shown, once its scene is there. */
function shownScene(store: Store): NodeData | null {
  const root = store.scene?.root;
  return root?.kind === "assembly" ? root : null;
}

/** A node's name, with its component's when that is another. */
function nodeLabel(name: string, component: string): TemplateResult | string {
  return name === component ? name : html`${name} <span class="component">${component}</span>`;
}

/** Whether the tree lists a node: purchased parts only with "List hardware" on. */
function listed(node: NodeData, store: Store): boolean {
  return store.settings.listHardware || node.kind !== "part" || store.scene?.parts[node.part]?.kind !== "purchased";
}

/** Whether a listed node, or one in it, matches the filter. */
function matches(node: NodeData, query: string, store: Store): boolean {
  if (!listed(node, store)) {
    return false;
  }
  if (!query) {
    return true;
  }
  if (node.name.toLowerCase().includes(query) || node.component.toLowerCase().includes(query)) {
    return true;
  }
  return childrenOf(node).some((child) => matches(child, query, store));
}

function renderNodes(parent: NodeData, context: Context): (TemplateResult | typeof nothing)[] {
  return childrenOf(parent).map((child) => renderNode(child, context));
}

function renderNode(node: NodeData, context: Context): TemplateResult | typeof nothing {
  const { store, state, query, badges } = context;
  if (!matches(node, query, store)) {
    return nothing;
  }
  const selection = store.selection;
  const onPath = selection.startsWith(node.path + "/");
  const expanded = Boolean(query) || onPath || state.expanded.has(node.path);
  const highlighted = store.highlight.has(node.path);
  return html`
    <wa-tree-item
      data-path=${node.path}
      data-node=${node.path}
      data-visibility=${store.visibility(node)}
      aria-keyshortcuts="H Shift+H"
      .selected=${selection === node.path}
      .expanded=${expanded}
      class=${highlighted ? "highlighted" : ""}
    >
      <span class="node ${node.kind}">${nodeLabel(node.name, node.component)}</span
      >${badge(badges?.node(node.path) ?? null)}${eye(node, store)}
      ${node.kind === "assembly" ? renderNodes(node, context) : nothing}
    </wa-tree-item>
  `;
}
