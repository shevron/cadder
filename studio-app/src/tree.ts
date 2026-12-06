// The left panel: the project's assemblies (the one shown expanded into its tree) and parts.

import { html, nothing, type TemplateResult } from "lit";
import type { AssemblyTreeData, NodeData } from "./api";
import { type Store } from "./store";

/** Statuses to mark items with (the Changes tab's diff); null: unmarked. */
export interface Badges {
  part(name: string): string | null;
  assembly(name: string): string | null;
  node(path: string): string | null; // in the assembly shown; "inside": a change below it
}

function badge(status: string | null): TemplateResult | typeof nothing {
  if (!status) return nothing;
  if (status === "inside") return html`<span class="badge-dot" title="changes inside"></span>`;
  const kind = status === "moved" || status === "modified" ? "changed" : status;
  return html`<span class="badge ${kind}">${status}</span>`;
}

export interface TreeState {
  query: string;
  expanded: Set<string>; // node paths the user expanded ("" is the assembly itself)
}

/** The tree items for the project. */
export function renderTree(store: Store, state: TreeState, badges?: Badges): TemplateResult {
  const project = store.project;
  if (!project) return html``;
  const view = store.view;
  const query = state.query.trim().toLowerCase();
  const scene = store.scene;
  return html`
    <wa-tree class="tree" selection="single">
      <wa-tree-item expanded data-group>
        <span class="group">Assemblies</span>
        ${[...project.assemblies]
          .sort((a, b) => Number(b.name === project.root_assembly) - Number(a.name === project.root_assembly))
          .map((assembly) => {
          const active = view.type === "assembly" && view.name === assembly.name;
          const root = active && scene?.root.kind === "assembly" ? scene.root : null;
          return html`
            <wa-tree-item
              data-assembly=${assembly.name}
              .selected=${active && store.selection === ""}
              .expanded=${active}
              title=${assembly.description}
            >
              <span class="node assembly">${assembly.name}</span>${badge(badges?.assembly(assembly.name) ?? null)}
              ${root
                ? (root.children ?? []).map((child) => renderNode(child, store, state, query, badges))
                : assembly.name === project.root_assembly && project.assembly_tree
                  ? project.assembly_tree.children.map((child) => renderAssemblyNode(child, assembly.name))
                  : nothing}
            </wa-tree-item>
          `;
        })}
      </wa-tree-item>
      <wa-tree-item data-group .expanded=${view.type === "part"}>
        <span class="group">Parts</span>
        ${project.parts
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

/** A sub-assembly of the project's root assembly, while the root isn't the one shown: picking it
 * shows the root with the sub-assembly selected. */
function renderAssemblyNode(node: AssemblyTreeData, root: string): TemplateResult {
  return html`
    <wa-tree-item data-assembly=${root} data-subpath=${node.path} title=${node.description}>
      <span class="node assembly">${node.name}</span>
      ${node.children.map((child) => renderAssemblyNode(child, root))}
    </wa-tree-item>
  `;
}

function matches(node: NodeData, query: string): boolean {
  if (!query) return true;
  if (node.name.toLowerCase().includes(query) || node.component.toLowerCase().includes(query)) return true;
  return (node.children ?? []).some((child) => matches(child, query));
}

function renderNode(
  node: NodeData,
  store: Store,
  state: TreeState,
  query: string,
  badges?: Badges,
): TemplateResult | typeof nothing {
  if (!matches(node, query)) return nothing;
  const selection = store.selection;
  const onPath = selection.startsWith(node.path + "/");
  const expanded = Boolean(query) || onPath || state.expanded.has(node.path);
  const highlighted = store.highlight.has(node.path);
  const label = node.name === node.component ? node.name : html`${node.name} <span class="component">${node.component}</span>`;
  return html`
    <wa-tree-item
      data-path=${node.path}
      .selected=${selection === node.path}
      .expanded=${expanded}
      class=${highlighted ? "highlighted" : ""}
    >
      <span class="node ${node.kind}">${label}</span>${badge(badges?.node(node.path) ?? null)}
      ${node.kind === "assembly" ? (node.children ?? []).map((child) => renderNode(child, store, state, query, badges)) : nothing}
    </wa-tree-item>
  `;
}
