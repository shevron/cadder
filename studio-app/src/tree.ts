// The left panel: the project's assemblies, each listed once in the tree of the top-level one that
// holds it (the one shown expanded into its scene's nodes), and parts.

import { html, nothing, type TemplateResult } from "lit";
import type { AssemblyTreeData, NodeData } from "./api";
import { type Store } from "./store";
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
          .map(
            (part) => html`
              <wa-tree-item
                data-part=${part.id}
                .selected=${view.type === "part" && view.id === part.id}
                title=${part.description}
              >
                <span class="node part ${part.kind}">${part.name}</span>${badge(badges?.part(part.name) ?? null)}
              </wa-tree-item>
            `,
          )}
      </wa-tree-item>
    </wa-tree>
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
  const here = shown?.top === top ? shown.path : null;
  const isShown = here === node.path;
  const holdsShown = here !== null && !isShown && (node.path === "" || here.startsWith(node.path + "/"));
  const scene = isShown && store.scene?.root.kind === "assembly" ? store.scene.root : null;
  const nested = node.path !== "" && !isShown;
  const label =
    node.path && node.name !== node.assembly
      ? html`${node.name} <span class="component">${node.assembly}</span>`
      : node.name;
  const status = nested ? null : (badges?.assembly(node.assembly) ?? null);
  return html`
    <wa-tree-item
      data-assembly=${nested ? top : node.assembly}
      data-subpath=${nested ? node.path : nothing}
      data-node=${scene ? scene.path : nothing}
      data-visibility=${scene ? store.visibility(scene) : nothing}
      aria-keyshortcuts=${scene ? "H Shift+H" : nothing}
      .selected=${isShown && store.selection === ""}
      .expanded=${isShown || holdsShown}
      title=${node.description}
    >
      <span class="node assembly">${label}</span>${badge(status)}${scene ? eye(scene, store) : nothing}
      ${
        scene
          ? (scene.children ?? []).map((child) => renderNode(child, store, context.state, context.query, badges))
          : node.children.map((child) => renderAssembly(child, top, context))
      }
    </wa-tree-item>
  `;
}

/** Whether the tree lists a node: purchased parts only with "List hardware" on. */
function listed(node: NodeData, store: Store): boolean {
  return store.settings.listHardware || node.kind !== "part" || store.scene?.parts[node.part!]?.kind !== "purchased";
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
  return (node.children ?? []).some((child) => matches(child, query, store));
}

function renderNode(
  node: NodeData,
  store: Store,
  state: TreeState,
  query: string,
  badges?: Badges,
): TemplateResult | typeof nothing {
  if (!matches(node, query, store)) {
    return nothing;
  }
  const selection = store.selection;
  const onPath = selection.startsWith(node.path + "/");
  const expanded = Boolean(query) || onPath || state.expanded.has(node.path);
  const highlighted = store.highlight.has(node.path);
  const label =
    node.name === node.component ? node.name : html`${node.name} <span class="component">${node.component}</span>`;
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
      <span class="node ${node.kind}">${label}</span>${badge(badges?.node(node.path) ?? null)}${eye(node, store)}
      ${node.kind === "assembly" ? (node.children ?? []).map((child) => renderNode(child, store, state, query, badges)) : nothing}
    </wa-tree-item>
  `;
}
