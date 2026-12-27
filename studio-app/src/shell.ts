// The shell's shared pieces: the draggable divider of the narrow column and the buttons that
// hide and show it (layout.ts holds the state; shell.css the look).

import { html, nothing, type TemplateResult } from "lit";
import type { ShellLayout } from "./layout";
import { iconButton, segmented } from "./ui";

const STEP = 24;
const px = (name: string) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name)) || 0;
const MIN_TREE = () => px("--panel-min-tree");
const MIN_INFO = () => px("--panel-min-details");

/** The divider between the tree and the details in the narrow column. */
export function divider(layout: ShellLayout): TemplateResult {
  const limits = (el: HTMLElement): [number, number] => {
    const shell = el.closest<HTMLElement>(".shell")!;
    const info = shell.querySelector<HTMLElement>(".panel.info")!;
    const tree = shell.querySelector<HTMLElement>(".panel.tree")!;
    const total = tree.offsetHeight + el.offsetHeight + info.offsetHeight;
    return [MIN_TREE(), Math.max(MIN_TREE(), total - el.offsetHeight - MIN_INFO())];
  };
  const height = (el: HTMLElement) =>
    el.closest<HTMLElement>(".shell")!.querySelector<HTMLElement>(".panel.tree")!.offsetHeight;
  const move = (el: HTMLElement, wanted: number) => {
    const [low, high] = limits(el);
    layout.setDivider(Math.min(high, Math.max(low, wanted)));
  };
  return html`<div
    class="divider-h"
    role="separator"
    aria-orientation="horizontal"
    aria-label="Resize the tree and the details"
    aria-valuemin=${MIN_TREE()}
    aria-valuenow=${layout.state.dividerPx ?? nothing}
    tabindex="0"
    @pointerdown=${(e: PointerEvent) => {
      const el = e.currentTarget as HTMLElement;
      el.setPointerCapture(e.pointerId);
      const y0 = e.clientY;
      const px0 = height(el);
      const drag = (m: PointerEvent) => move(el, px0 + m.clientY - y0);
      const stop = () => {
        el.removeEventListener("pointermove", drag);
        el.removeEventListener("pointerup", stop);
      };
      el.addEventListener("pointermove", drag);
      el.addEventListener("pointerup", stop);
    }}
    @keydown=${(e: KeyboardEvent) => {
      const el = e.currentTarget as HTMLElement;
      if (e.key === "ArrowUp") {
        move(el, height(el) - STEP);
      } else if (e.key === "ArrowDown") {
        move(el, height(el) + STEP);
      } else {
        return;
      }
      e.preventDefault();
    }}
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
