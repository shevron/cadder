// The left panel: the project's assemblies (the one shown expanded into its tree) and parts.

import { html, nothing, type TemplateResult } from "lit";
import type { NodeData } from "./api";
import { type Store } from "./store";

export interface TreeState {
  query: string;
  expanded: Set<string>; // node paths the user expanded ("" is the assembly itself)
}

/** The tree items for the project. */
export function renderTree(store: Store, state: TreeState): TemplateResult {
  const project = store.project;
  if (!project) return html``;
  const view = store.view;
  const query = state.query.trim().toLowerCase();
  const scene = store.scene;
  return html`
    <wa-tree class="tree" selection="single">
      <wa-tree-item expanded data-group>
        <span class="group">Assemblies</span>
        ${project.assemblies.map((assembly) => {
          const active = view.type === "assembly" && view.name === assembly.name;
          const root = active && scene?.root.kind === "assembly" ? scene.root : null;
          return html`
            <wa-tree-item
              data-assembly=${assembly.name}
              .selected=${active && store.selection === ""}
              .expanded=${active}
              title=${assembly.description}
            >
              <span class="node assembly">${assembly.name}</span>
              ${root ? (root.children ?? []).map((child) => renderNode(child, store, state, query)) : nothing}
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
                <span class="node part ${part.kind}">${part.name}</span>
              </wa-tree-item>
            `,
          )}
      </wa-tree-item>
    </wa-tree>
  `;
}

function matches(node: NodeData, query: string): boolean {
  if (!query) return true;
  if (node.name.toLowerCase().includes(query) || node.component.toLowerCase().includes(query)) return true;
  return (node.children ?? []).some((child) => matches(child, query));
}

function renderNode(node: NodeData, store: Store, state: TreeState, query: string): TemplateResult | typeof nothing {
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
      <span class="node ${node.kind}">${label}</span>
      ${node.kind === "assembly" ? (node.children ?? []).map((child) => renderNode(child, store, state, query)) : nothing}
    </wa-tree-item>
  `;
}
