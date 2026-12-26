// The Changes tab's choice of two revisions to compare; after a comparison it folds into one row (changes.ts).

import { html, nothing, type TemplateResult } from "lit";
import { type DiffData, type DiffStore, revisionName, shortRevisionName } from "./diff";
import { button, message, select } from "./ui";

/** The pickers, or their one row when there is a diff and they are not being edited. */
export function renderPicker(
  store: DiffStore,
  editing: boolean,
  setEditing: (editing: boolean) => void,
): TemplateResult {
  const running = store.status.state === "running";
  if (store.data && !editing) {
    return renderFolded(store.data, running, () => setEditing(true));
  }
  const failed = store.status.state === "error" || store.error;
  return html`
    <div class="picker">
      <label>From ${revisionSelect(store, "a", "From revision")}</label>
      <label>To ${revisionSelect(store, "b", "To revision")}</label>
      <div class="row">
        ${button("Compare", {
          kind: "primary",
          disabled: running || !store.revisions.length,
          onClick: () => {
            setEditing(false);
            void store.compare();
          },
        })}
        ${running ? html`<wa-spinner></wa-spinner><span class="muted">${store.status.step}…</span>` : nothing}
      </div>
      ${
        failed
          ? message(
              "danger",
              html`<strong>The diff failed</strong>`,
              html`<pre>${store.error || store.status.error}</pre>`,
            )
          : nothing
      }
    </div>
  `;
}

function renderFolded({ a, b }: DiffData, running: boolean, onEdit: () => void): TemplateResult {
  return html`<div class="picker folded">
    <span class="summary-row" title=${`${revisionName(a)} to ${revisionName(b)}`}
      >${shortRevisionName(a)} to ${shortRevisionName(b)}</span
    >
    ${running ? html`<wa-spinner></wa-spinner>` : nothing}
    ${button("Edit", { kind: "ghost", small: true, onClick: onEdit })}
  </div>`;
}

function revisionSelect(store: DiffStore, which: "a" | "b", label: string): TemplateResult {
  return select({
    label,
    value: store[which],
    disabled: store.status.state === "running",
    options: store.revisions.map((r) => ({ value: r.name, text: r.label })),
    onChange: (value) => (store[which] = value),
  });
}
