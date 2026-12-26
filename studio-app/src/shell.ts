// The shell's shared pieces: the draggable divider of the narrow column and the buttons that
// hide and show it (layout.ts holds the state; shell.css the look).

import { html, nothing, type TemplateResult } from "lit";
import { listenerOf } from "./dom";
import { required } from "./guards";
import { type ShellLayout, tokenNumber } from "./layout";
import { iconButton, segmented } from "./ui";

const STEP = 24;

function minTree(): number {
  return tokenNumber("--panel-min-tree");
}

/** The floating panel `name` of the shell that `el` is in. */
function panelNear(el: HTMLElement, name: "tree" | "info"): HTMLElement {
  const panel = el.closest(".shell")?.querySelector<HTMLElement>(`.panel.${name}`);
  return required(panel, `the panel "${name}"`);
}

/** Give the tree the height `wanted`, within what leaves the details their minimum. */
function moveDivider(layout: ShellLayout, el: HTMLElement, wanted: number): void {
  const room = panelNear(el, "tree").offsetHeight + panelNear(el, "info").offsetHeight;
  const low = minTree();
  const high = Math.max(low, room - tokenNumber("--panel-min-details"));
  layout.setDivider(Math.min(high, Math.max(low, wanted)));
}

function dragDivider(layout: ShellLayout, e: PointerEvent): void {
  const el = listenerOf(e);
  el.setPointerCapture(e.pointerId);
  const start = panelNear(el, "tree").offsetHeight - e.clientY;
  function drag(m: PointerEvent): void {
    moveDivider(layout, el, start + m.clientY);
  }
  el.addEventListener("pointermove", drag);
  el.addEventListener("pointerup", () => el.removeEventListener("pointermove", drag), { once: true });
}

function dividerKey(layout: ShellLayout, e: KeyboardEvent): void {
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") {
    return;
  }
  const el = listenerOf(e);
  moveDivider(layout, el, panelNear(el, "tree").offsetHeight + (e.key === "ArrowUp" ? -STEP : STEP));
  e.preventDefault();
}

/** The divider between the tree and the details in the narrow column. */
export function divider(layout: ShellLayout): TemplateResult {
  return html`<div
    class="divider-h"
    role="separator"
    aria-orientation="horizontal"
    aria-label="Resize the tree and the details"
    aria-valuemin=${minTree()}
    aria-valuenow=${layout.state.dividerPx ?? nothing}
    tabindex="0"
    @pointerdown=${(e: PointerEvent) => dragDivider(layout, e)}
    @keydown=${(e: KeyboardEvent) => dividerKey(layout, e)}
    @dblclick=${() => layout.setDivider(null)}
  ></div>`;
}

/** The button at the column's top edge that hides it, and the one on the right edge that brings it back. */
export function columnToggles(layout: ShellLayout): { bar: TemplateResult; open: TemplateResult | typeof nothing } {
  const open = layout.columnOpen;
  return {
    bar: html`<div class="column-bar">
      ${iconButton("chevron-down", "Hide the side column", () => layout.toggleColumn(), { expanded: true, class: "collapse-column" })}
    </div>`,
    open: open
      ? nothing
      : html`<div class="column-open">
          ${iconButton("chevron-down", "Show the side column", () => layout.toggleColumn(), { expanded: false, class: "collapse-column" })}
        </div>`,
  };
}

/** The Changes view's modes: a floating radiogroup at the top center, the legend chips under it. */
export function viewModeBar<T extends string>(
  modes: { value: T; label: string; title?: string }[],
  current: T,
  select: (value: T) => void,
  legend: TemplateResult | typeof nothing,
): TemplateResult {
  return html`<div class="over mode-bar">
    <div class="mode-bar-box">${segmented(modes, current, select, { radio: true, label: "View mode" })}</div>
    ${legend}
  </div>`;
}
