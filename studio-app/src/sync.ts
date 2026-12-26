// The sync state next to the cog: whether the page shows the project's sources as they are now (spec:
// SyncStatus). Never green when the studio cannot tell.

import { html, nothing, type TemplateResult } from "lit";
import type { Store } from "./store";
import { button } from "./ui";

/** The state; `compact` leaves out the words where a dot can stand for them. */
export function renderSync(store: Store, compact: boolean): TemplateResult {
  if (store.reloading) {
    return html`<span id="sync-state" class="sync" role="status"><wa-spinner></wa-spinner>Reloading…</span
      >${tooltip("Reloading the project from its sources.")}`;
  }
  if (store.reloadFailed) {
    return html`<span id="sync-state" class="sync failed" role="status"
        ><span class="ui-icon circle-alert" aria-hidden="true"></span>Could not
        reload${button("Retry", { kind: "ghost", small: true, onClick: () => void store.reload() })}</span
      >${tooltip("The project could not be reloaded from its sources. Retry, or check the output of the studio.")}`;
  }
  if (store.sourcesChanged) {
    return html`<span id="sync-state" class="sync warning" role="status"
        ><span class="dot"></span>Sources
        changed${button("Reload", { small: true, onClick: () => void store.reload() })}</span
      >${tooltip("The project's sources changed since they were loaded. Reload to see the new design.")}`;
  }
  if (store.statusUnknown) {
    return html`<span id="sync-state" class="sync unknown" role="status" aria-label="Status unknown"
        ><span class="dot"></span>${compact ? nothing : "Status unknown"}</span
      >${tooltip("The studio cannot tell whether the sources changed: the server does not answer.")}`;
  }
  const when = store.lastChecked ? ` Last checked at ${store.lastChecked.toLocaleTimeString()}.` : "";
  return html`<span id="sync-state" class="sync" role="status" aria-label="Up to date"
      ><span class="dot"></span>${compact ? nothing : "Up to date"}</span
    >${tooltip(`The sources are as they were when the project was loaded.${when}`)}`;
}

function tooltip(text: string): TemplateResult {
  return html`<wa-tooltip for="sync-state" placement="bottom">${text}</wa-tooltip>`;
}
