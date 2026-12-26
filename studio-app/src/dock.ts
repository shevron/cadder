// The dock at the bottom center of a 3D view: its buttons, its select, the section plane's controls and, at
// phone width, the More menu (the spec is studio-app/design/components.md; the look is in ui.css).

import { html, nothing, type TemplateResult } from "lit";
import { icon, type IconName, slider } from "./ui";

// --- Dock ------------------------------------------------------------------------------------

export interface DockButton {
  id: string; // unique: the tooltip is attached to it
  icon?: IconName; // none: the label always shows
  text: string; // the label, and the aria-label when only the icon shows
  axis?: string; // a letter drawn beside the icon (the section planes)
  tip?: string; // the tooltip's text, if more than the label
  pressed?: boolean; // a toggle or a radio
  radio?: boolean; // one of a radiogroup: aria-checked, not aria-pressed
  disabled?: boolean;
  onClick: () => void;
}

/** One button of the viewport dock: an icon with a text label (hidden when the dock shows icons only). */
export function dockButton(b: DockButton): TemplateResult {
  const state = b.radio
    ? { role: "radio", "aria-checked": String(!!b.pressed) }
    : { "aria-pressed": b.pressed === undefined ? undefined : String(b.pressed) };
  return html`<button
      id=${b.id}
      type="button"
      class="dock-button ${b.icon ? "" : "no-icon"}"
      aria-label=${b.axis ? `${b.text} ${b.axis}` : b.text}
      role=${state.role ?? nothing}
      aria-checked=${state["aria-checked"] ?? nothing}
      aria-pressed=${state["aria-pressed"] ?? nothing}
      ?disabled=${b.disabled}
      @click=${b.onClick}
    >
      ${b.icon ? icon(b.icon, "md") : nothing}<span class="label">${b.text}</span
      >${b.axis ? html`<span class="axis">${b.axis}</span>` : nothing}</button
    ><wa-tooltip for=${b.id} placement="top">${b.tip ?? (b.axis ? `${b.text} ${b.axis}` : b.text)}</wa-tooltip>`;
}

/** The dock: groups of buttons with a thin divider between them. */
export function dock(
  groups: (TemplateResult | typeof nothing)[],
  label = "Viewport tools",
  above?: TemplateResult,
): TemplateResult {
  const shown = groups.filter((g) => g !== nothing);
  return html`<div class="dock-zone">
    ${above ?? nothing}
    <div class="dock" role="toolbar" aria-label=${label} @keydown=${dockKeys} @focusin=${dockFocus}>
      ${shown.map((g, i) => html`${i ? html`<span class="dock-divider" role="separator" aria-orientation="vertical"></span>` : nothing}${g}`)}
    </div>
  </div>`;
}

/** A group of dock buttons; a radiogroup when it holds one exclusive choice. */
export function dockGroup(buttons: TemplateResult[], radiogroup?: string): TemplateResult {
  return html`<div class="dock-group" role=${radiogroup ? "radiogroup" : nothing} aria-label=${radiogroup ?? nothing}>
    ${buttons}
  </div>`;
}

const rovers = new WeakMap<HTMLElement, HTMLElement>(); // each dock's one tab stop

function dockItems(toolbar: HTMLElement): HTMLElement[] {
  return [...toolbar.querySelectorAll<HTMLElement>("button:not(:disabled), select:not(:disabled)")];
}

/** The dock is one tab stop (a roving tabindex): the last focused item, else the first. Call after rendering. */
export function normalizeDock(toolbar: HTMLElement): void {
  const items = dockItems(toolbar);
  let rover = rovers.get(toolbar);
  if (!rover || !items.includes(rover)) {
    rover = items[0];
  }
  rovers.set(toolbar, rover);
  for (const item of items) {
    item.tabIndex = item === rover ? 0 : -1;
  }
}

function dockFocus(event: FocusEvent): void {
  const toolbar = event.currentTarget as HTMLElement;
  const target = (event.target as HTMLElement).closest<HTMLElement>("button, select");
  if (target && dockItems(toolbar).includes(target)) {
    rovers.set(toolbar, target);
    normalizeDock(toolbar);
  }
}

/** Arrow keys, Home and End move between the dock's buttons. */
function dockKeys(event: KeyboardEvent): void {
  if ((event.target as HTMLElement).closest(".dock-menu")) {
    // the More menu has its own keys
    return;
  }
  const keys: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1 };
  const buttons = dockItems(event.currentTarget as HTMLElement);
  const at = buttons.indexOf(document.activeElement as HTMLElement);
  if (at < 0) {
    return;
  }
  let next = -1;
  if (event.key in keys) {
    next = (at + keys[event.key] + buttons.length) % buttons.length;
  } else if (event.key === "Home") {
    next = 0;
  } else if (event.key === "End") {
    next = buttons.length - 1;
  }
  if (next < 0) {
    return;
  }
  event.preventDefault();
  buttons[next].focus();
}

// --- The section plane ------------------------------------------------------------------------

export type Axis = "x" | "y" | "z";

/** A section plane across an axis; the 3D view keeps the side below `position`. */
export interface Section {
  axis: Axis;
  position: number;
  range: [number, number]; // from one end of the model to the other
}

/** A section through the middle of `box`. */
export function middleSection(axis: Axis, box: { min: Record<Axis, number>; max: Record<Axis, number> }): Section {
  const range: [number, number] = [box.min[axis], box.max[axis]];
  return { axis, range, position: (range[0] + range[1]) / 2 };
}

/** The dock's three section buttons, their ids starting with `prefix`; `current` is the axis that is cut now. */
export function sectionButtons(
  prefix: string,
  current: Axis | undefined,
  onChoose: (axis: Axis) => void,
): DockButton[] {
  return (["x", "y", "z"] as const).map((axis) => sectionButton(prefix, axis, current === axis, () => onChoose(axis)));
}

function sectionButton(prefix: string, axis: Axis, pressed: boolean, onClick: () => void): DockButton {
  const id = `${prefix}-section-${axis}`;
  const tip = `Cut along ${axis}`;
  return { id, icon: "section-plane", text: "Section", axis: axis.toUpperCase(), tip, pressed, onClick };
}

/** The pill above the dock that moves the section plane. */
export function sectionPill(
  section: Section,
  onInput: (position: number) => void,
  extra: TemplateResult | typeof nothing = nothing,
): TemplateResult {
  const [low, high] = section.range;
  return html`<div class="section-pill">
    <span>Section ${section.axis.toUpperCase()}</span>
    ${slider({
      label: "Section position",
      class: "section",
      min: low,
      max: high,
      step: (high - low) / 400,
      value: section.position,
      onInput,
    })}
    ${extra}
  </div>`;
}

// --- Dock select -----------------------------------------------------------------------------

export interface DockSelectOptions {
  label: string;
  icon: IconName;
  placeholder: string; // the prompt shown while nothing is chosen
  options: { value: string; text: string }[];
  onChange: (value: string) => void;
}

/** A select in the dock's look: the icon, the prompt and a chevron; icon-only, a square button
 * with the native select laid over it at zero opacity (the platform picker still opens). */
export function dockSelect(o: DockSelectOptions): TemplateResult {
  return html`<span class="dock-select">
    ${icon(o.icon, "md")}
    <select
      aria-label=${o.label}
      title=${o.label}
      @change=${(e: Event) => {
        const el = e.target as HTMLSelectElement;
        o.onChange(el.value);
        el.value = "";
      }}
    >
      <option value="" disabled selected>${o.placeholder}</option>
      ${o.options.map((x) => html`<option value=${x.value}>${x.text}</option>`)}
    </select>
    <span class="ui-icon chevron-down dock-chevron" aria-hidden="true"></span>
  </span>`;
}

// --- The dock's More menu (phone width) -------------------------------------------------------

export interface MenuItem {
  text: string;
  icon?: IconName;
  axis?: string;
  pressed?: boolean; // a toggle: it keeps the menu open when chosen
  onClick?: () => void;
  select?: { options: { value: string; text: string }[]; onChange: (value: string) => void }; // a Look from row
  slider?: { min: number; max: number; step: number; value: number; onInput: (value: number) => void }; // an Opacity row
}

/** A dock button as a row of the More menu. */
export function menuItemOf({ text, axis, icon: name, pressed, onClick }: DockButton): MenuItem {
  return { text, axis, icon: name, pressed, onClick };
}

function focusables(menu: HTMLElement): HTMLElement[] {
  return [...menu.querySelectorAll<HTMLElement>(".menu-item, select, wa-slider")];
}

/** A row of the More menu: a select, a slider or a button. */
function menuItem(item: MenuItem, setOpen: (open: boolean) => void): TemplateResult {
  if (item.select) {
    return menuSelect(item.text, item.select, setOpen);
  }
  return item.slider ? menuSlider(item.text, item.slider) : menuButton(item, setOpen);
}

function menuSelect(
  text: string,
  choice: NonNullable<MenuItem["select"]>,
  setOpen: (open: boolean) => void,
): TemplateResult {
  return html`<label class="menu-select"
    >${text}<select
      aria-label=${text}
      @change=${(e: Event) => {
        const el = e.target as HTMLSelectElement;
        choice.onChange(el.value);
        el.value = "";
        setOpen(false);
      }}
    >
      <option value="" disabled selected>Choose…</option>
      ${choice.options.map((o) => html`<option value=${o.value}>${o.text}</option>`)}
    </select></label
  >`;
}

function menuSlider(text: string, range: NonNullable<MenuItem["slider"]>): TemplateResult {
  return html`<label class="menu-slider"
    >${text}<wa-slider
      class="ui-slider"
      aria-label=${text}
      min=${range.min}
      max=${range.max}
      step=${range.step}
      .value=${range.value}
      @input=${(e: Event) => range.onInput(Number((e.target as HTMLInputElement).value))}
    ></wa-slider
  ></label>`;
}

function menuButton(item: MenuItem, setOpen: (open: boolean) => void): TemplateResult {
  return html`<button
    type="button"
    role="menuitemcheckbox"
    class="menu-item"
    aria-checked=${String(!!item.pressed)}
    @click=${() => {
      item.onClick?.();
      // a one-shot item closes the menu, a toggle keeps it open
      if (item.pressed === undefined) {
        setOpen(false);
      }
    }}
  >
    ${item.icon ? icon(item.icon, "md") : nothing}<span>${item.text}${item.axis ? ` ${item.axis}` : ""}</span>
  </button>`;
}

/** Close the menu; the focus goes back to its button. */
function closeMenu(root: HTMLElement, setOpen: (open: boolean) => void): void {
  setOpen(false);
  root.querySelector<HTMLElement>(":scope > button")?.focus();
}

/** Arrow keys, Home and End move between the open menu's rows; Escape closes it. */
function menuKey(e: KeyboardEvent, setOpen: (open: boolean) => void): void {
  const root = e.currentTarget as HTMLElement;
  if (e.key === "Escape") {
    closeMenu(root, setOpen);
    return;
  }
  const menu = root.querySelector<HTMLElement>(".dock-menu");
  if (!menu) {
    return;
  }
  const rows = focusables(menu);
  const row = document.activeElement?.closest<HTMLElement>(".menu-item, select, wa-slider");
  const at = row ? rows.indexOf(row) : -1;
  const move: Record<string, number> = {
    ArrowDown: at + 1,
    ArrowUp: at < 0 ? rows.length - 1 : at - 1,
    Home: 0,
    End: rows.length - 1,
  };
  const forSlider = document.activeElement?.tagName === "WA-SLIDER" && (e.key === "Home" || e.key === "End");
  if (!(e.key in move) || forSlider) {
    return;
  }
  e.preventDefault();
  rows[(move[e.key] + rows.length) % rows.length]?.focus();
}

/** Up and Down on the More button open the menu, on its last or its first row. */
function moreButtonKey(e: KeyboardEvent, setOpen: (open: boolean) => void): void {
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") {
    return;
  }
  e.preventDefault();
  e.stopPropagation();
  const moreButton = e.currentTarget as HTMLElement;
  setOpen(true);
  const end = e.key === "ArrowUp" ? -1 : 0;
  requestAnimationFrame(() => requestAnimationFrame(() => enterMenu(moreButton, end))); // once it is drawn
}

/** Focus the first (0) or the last (-1) row of the button's menu, unless another key has moved on already. */
function enterMenu(moreButton: HTMLElement, end: 0 | -1): void {
  const menu = moreButton.closest(".dock-more")?.querySelector<HTMLElement>(".dock-menu");
  if (menu && document.activeElement === moreButton) {
    focusables(menu).at(end)?.focus();
  }
}

/** The More button of the phone-width dock and its menu: the tools that no longer fit. */
export function dockMore(
  items: MenuItem[],
  open: boolean,
  setOpen: (open: boolean) => void,
  id = "d-more",
): TemplateResult {
  return html`<span
    class="dock-more"
    @focusout=${(e: FocusEvent) => {
      if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node | null)) {
        setOpen(false);
      }
    }}
    @keydown=${(e: KeyboardEvent) => menuKey(e, setOpen)}
  >
    <button
      id=${id}
      type="button"
      class="dock-button"
      aria-label="More tools"
      aria-haspopup="menu"
      aria-expanded=${String(open)}
      @click=${() => setOpen(!open)}
      @keydown=${open ? nothing : (e: KeyboardEvent) => moreButtonKey(e, setOpen)}
    >
      ${icon("more", "md")}
    </button>
    <wa-tooltip for=${id} placement="top">More tools</wa-tooltip>
    ${
      open
        ? html`<div class="dock-menu" role="menu" aria-label="More tools">
            ${items.map((item) => menuItem(item, setOpen))}
          </div>`
        : nothing
    }
  </span>`;
}
