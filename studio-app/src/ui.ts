// The shared UI primitives as Lit template helpers (light DOM, styled by ui.css; the spec is
// studio-app/design/components.md): Button, DownloadMenu, Toggle, SegmentedControl, StatusBadge, Message, Slider, Select, Checkbox
// and TextField.
// Importing this module also loads the Web Awesome components they use, so the studio and the
// single-file report get them the same way.

import "@awesome.me/webawesome/dist/components/button/button.js";
import "@awesome.me/webawesome/dist/components/checkbox/checkbox.js";
import "@awesome.me/webawesome/dist/components/dropdown/dropdown.js";
import "@awesome.me/webawesome/dist/components/dropdown-item/dropdown-item.js";
import "@awesome.me/webawesome/dist/components/input/input.js";
import "@awesome.me/webawesome/dist/components/slider/slider.js";
import "@awesome.me/webawesome/dist/components/spinner/spinner.js";
import "@awesome.me/webawesome/dist/components/tooltip/tooltip.js";
import { html, nothing, type TemplateResult } from "lit";
import { live } from "lit/directives/live.js";

// --- Button ----------------------------------------------------------------------------------

export interface ButtonOptions {
  kind?: "primary" | "secondary" | "ghost"; // default: secondary
  small?: boolean;
  disabled?: boolean;
  loading?: boolean;
  title?: string;
  label?: string; // aria-label, when the button holds only an icon
  href?: string; // a download: a button that links
  download?: boolean;
  onClick?: () => void;
}

/** A button: `wa-button`, variant and appearance by weight (primary: brand, accent; secondary:
 * neutral, outlined; ghost: neutral, plain). One primary per panel at most. */
export function button(text: TemplateResult | string, options: ButtonOptions = {}): TemplateResult {
  const kind = options.kind ?? "secondary";
  const [variant, appearance] = {
    primary: ["brand", "accent"],
    secondary: ["neutral", "outlined"],
    ghost: ["neutral", "plain"],
  }[kind];
  return html`<wa-button
    class="ui-button ${kind}"
    size=${options.small ? "small" : "medium"}
    variant=${variant}
    appearance=${appearance}
    ?disabled=${options.disabled}
    ?loading=${options.loading}
    title=${options.title ?? nothing}
    aria-label=${options.label ?? nothing}
    href=${options.href ?? nothing}
    ?download=${options.download}
    @click=${options.onClick ?? nothing}
    >${text}</wa-button
  >`;
}

/** A download: a secondary button that links to the file. */
export function download(
  text: string,
  href: string,
  options: Omit<ButtonOptions, "href" | "download"> = {},
): TemplateResult {
  return button(text, { ...options, href, download: true });
}

// --- DownloadMenu ----------------------------------------------------------------------------

export interface DownloadItem {
  label: string;
  hint: string; // what the file holds
  url: string;
  body?: () => object; // what to send for it, if it is made from more than its address
}

/** The Download button and its menu of file formats; `loading` while one of them is made. */
export function downloadMenu(
  items: DownloadItem[],
  loading: boolean,
  onSelect: (item: DownloadItem) => void,
): TemplateResult {
  const chosen = (event: CustomEvent<{ item: { value: string } }>): void => {
    const found = items.find((item) => item.url === event.detail.item.value);
    if (found) {
      onSelect(found);
    }
  };
  return html`<wa-dropdown class="ui-download" size="small" placement="top-start" @wa-select=${chosen}>
    <wa-button
      slot="trigger"
      class="ui-button secondary"
      size="small"
      variant="neutral"
      appearance="outlined"
      with-caret
      ?loading=${loading}
      >Download</wa-button
    >
    ${items.map(
      (item) =>
        html`<wa-dropdown-item .value=${item.url}
          >${item.label}<span class="ui-download-hint">${item.hint}</span></wa-dropdown-item
        >`,
    )}
  </wa-dropdown>`;
}

// --- Toggle ----------------------------------------------------------------------------------

/** A button that is on or off (`aria-pressed`): the panel variant, `accent-soft` when on. */
export function toggle(text: string, pressed: boolean, onClick: () => void, title?: string): TemplateResult {
  return html`<button
    type="button"
    class="ui-toggle"
    aria-pressed=${pressed}
    title=${title ?? nothing}
    @click=${onClick}
  >
    ${text}
  </button>`;
}

// --- SegmentedControl ------------------------------------------------------------------------

export interface Segment<T extends string> {
  value: T;
  label: string;
  title?: string;
}

/** A segmented control: two to four peer views or exclusive options. `nav` marks the active view
 * with `aria-current="page"` (the top bar); otherwise segments are `aria-pressed`. */
export function segmented<T extends string>(
  segments: Segment<T>[],
  current: T,
  onSelect: (value: T) => void,
  options: { nav?: boolean; label?: string; radio?: boolean } = {},
): TemplateResult {
  const keys = (event: KeyboardEvent) => {
    if (!options.radio) {
      return;
    }
    const at = segments.findIndex((s) => s.value === current);
    const move: Record<string, number> = {
      ArrowRight: at + 1,
      ArrowDown: at + 1,
      ArrowLeft: at - 1,
      ArrowUp: at - 1,
      Home: 0,
      End: segments.length - 1,
    };
    if (!(event.key in move)) {
      return;
    }
    event.preventDefault();
    const next = (move[event.key] + segments.length) % segments.length;
    onSelect(segments[next].value);
    void Promise.resolve().then(() =>
      requestAnimationFrame(() =>
        (event.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("[role=radio]")[next]?.focus(),
      ),
    );
  };
  const role = options.radio ? "radiogroup" : "group";
  return html`<div
    class="ui-segmented"
    role=${options.nav ? nothing : role}
    aria-label=${options.label ?? nothing}
    @keydown=${keys}
  >
    ${segments.map((segment) => {
      const chosen = segment.value === current;
      const tabStop = chosen ? "0" : "-1";
      return html`<button
        type="button"
        class="ui-segment"
        aria-current=${options.nav && chosen ? "page" : nothing}
        role=${options.radio ? "radio" : nothing}
        aria-checked=${options.radio ? String(chosen) : nothing}
        tabindex=${options.radio ? tabStop : nothing}
        aria-pressed=${options.nav || options.radio ? nothing : chosen}
        title=${segment.title ?? nothing}
        @click=${() => onSelect(segment.value)}
      >
        ${segment.label}
      </button>`;
    })}
  </div>`;
}

// --- StatusBadge -----------------------------------------------------------------------------

export type Tone = "neutral" | "accent" | "printed" | "success" | "warning" | "danger";

/** A short state: words on a soft fill (the `on-*-soft` partner as text). */
export function badge(text: string, tone: Tone = "neutral", title?: string): TemplateResult {
  return html`<span class="ui-badge ${tone}" title=${title ?? nothing}>${text}</span>`;
}

const VERDICT_TONES: Record<string, Tone> = { PASS: "success", MARGINAL: "warning", FAIL: "danger" };

/** The tone of a FEM verdict (PASS, MARGINAL, FAIL). */
export function verdictTone(verdict: string): Tone {
  return VERDICT_TONES[verdict] ?? "neutral";
}

const SIGNS: Record<string, [string, string]> = {
  added: ["+", "added"],
  removed: ["−", "removed"],
  modified: ["~", "modified"],
};

/** A change type: a sign badge (+ added, − removed, ~ modified) and its word. Other states
 * (unchanged, error) are plain badges. */
export function changeBadge(status: string, text = status): TemplateResult {
  const kind = status === "changed" || status === "moved" ? "modified" : status;
  const sign = SIGNS[kind];
  if (!sign) {
    return badge(text, status === "error" ? "danger" : "neutral");
  }
  return html`<span class="ui-change"
    ><span class="ui-sign ${sign[1]}" aria-hidden="true">${sign[0]}</span>${text}</span
  >`;
}

// --- Message ---------------------------------------------------------------------------------

/** An error, warning, success or note: an icon and a sentence on a soft fill. Longer detail
 * (a traceback) goes in as extra content. */
export function message(
  tone: "danger" | "warning" | "success" | "info",
  content: TemplateResult | string,
  extra: TemplateResult | typeof nothing = nothing,
): TemplateResult {
  return html`<div class="ui-message ${tone}" role=${tone === "danger" ? "alert" : "status"}>
    <span class="ui-message-icon" aria-hidden="true"></span>
    <div class="ui-message-body">
      <div>${content}</div>
      ${extra}
    </div>
  </div>`;
}

// --- Slider ----------------------------------------------------------------------------------

export interface SliderOptions {
  label: string; // the accessible name
  min: number;
  max: number;
  step: number;
  value: number;
  onInput: (value: number) => void;
  class?: string;
}

/** The slider: `wa-slider` everywhere. */
export function slider(options: SliderOptions): TemplateResult {
  return html`<wa-slider
    class="ui-slider ${options.class ?? ""}"
    size="small"
    label=${options.label}
    .min=${options.min}
    .max=${options.max}
    .step=${options.step}
    .value=${options.value}
    @input=${(e: Event) => options.onInput(Number((e.target as HTMLInputElement).value))}
  ></wa-slider>`;
}

// --- Select ----------------------------------------------------------------------------------

export interface SelectOptions {
  label: string; // the accessible name
  value: string;
  options: { value: string; text: string; title?: string }[];
  placeholder?: string; // a disabled prompt option ("View…"), shown while value is ""
  disabled?: boolean;
  small?: boolean; // toolbar height
  onChange: (value: string) => void;
}

/** A native `<select>` in the inputs' look, with a drawn chevron (the spec: Select). */
export function select(o: SelectOptions): TemplateResult {
  return html`<span class="ui-select ${o.small ? "small" : ""}">
    <select
      aria-label=${o.label}
      .value=${o.value}
      ?disabled=${o.disabled}
      @change=${(e: Event) => o.onChange((e.target as HTMLSelectElement).value)}
    >
      ${o.placeholder ? html`<option value="" disabled ?selected=${o.value === ""}>${o.placeholder}</option>` : nothing}
      ${o.options.map((x) => html`<option value=${x.value} title=${x.title ?? x.text} ?selected=${x.value === o.value}>${x.text}</option>`)}
    </select>
  </span>`;
}

// --- Checkbox --------------------------------------------------------------------------------

/** A filter or option that applies when changed: `wa-checkbox`, the label to the right. */
export function checkbox(label: string, checked: boolean, onChange: (checked: boolean) => void): TemplateResult {
  return html`<wa-checkbox
    class="ui-checkbox"
    size="small"
    .checked=${checked}
    @change=${(e: Event) => onChange((e.target as HTMLInputElement).checked)}
    >${label}</wa-checkbox
  >`;
}

// --- TextField -------------------------------------------------------------------------------

export interface FieldOptions {
  label: string; // visible, above the field; never carries the unit
  hideLabel?: boolean; // a group title names the field: the label stays for assistive technology only
  value: string;
  unit?: string; // a suffix inside the field
  number?: boolean;
  hint?: string;
  error?: string; // a danger message under the field (shown by the consumer after blur)
  onChange: (value: string) => void;
  onBlur?: (value: string) => void;
}

/** A single-line input with a visible label and the unit as a suffix inside (`wa-input`). */
export function field(o: FieldOptions): TemplateResult {
  return html`<wa-input
      class="ui-field ${o.number ? "number" : ""} ${o.hideLabel ? "hide-label" : ""}"
      type=${o.number ? "number" : "text"}
      label=${o.label}
      hint=${o.hint ?? ""}
      .value=${live(o.value)}
      ?data-invalid=${!!o.error}
      @change=${(e: Event) => o.onChange((e.target as HTMLInputElement).value)}
      @blur=${(e: Event) => o.onBlur?.((e.target as HTMLInputElement).value)}
      >${o.unit ? html`<span slot="end" class="ui-unit">${o.unit}</span>` : nothing}</wa-input
    >${o.error ? message("danger", o.error) : nothing}`;
}

// --- Icons -----------------------------------------------------------------------------------

export type IconName =
  | "cadder-mark"
  | "chevron-down"
  | "close"
  | "connections"
  | "edges"
  | "fit"
  | "ghost"
  | "handles"
  | "isolate"
  | "search"
  | "section-plane"
  | "settings"
  | "zoom-to-change"
  | "hardware"
  | "flip"
  | "look-from"
  | "more"
  | "reset"
  | "eye"
  | "eye-off";

/** An icon of design/icons, drawn in the text color (a CSS mask: `.ui-icon.<name>`). */
export function icon(name: IconName, size: "sm" | "md" = "sm"): TemplateResult {
  return html`<span class="ui-icon ${name} ${size}" aria-hidden="true"></span>`;
}

/** A ghost icon button (an aria-label is required): the cog, the collapse chevrons. */
export function iconButton(
  name: IconName,
  label: string,
  onClick: () => void,
  extra: { expanded?: boolean; class?: string; id?: string } = {},
): TemplateResult {
  return html`<button
    id=${extra.id ?? nothing}
    type="button"
    class="ui-icon-button ${extra.class ?? ""}"
    aria-label=${label}
    title=${label}
    aria-expanded=${extra.expanded === undefined ? nothing : String(extra.expanded)}
    @click=${onClick}
  >
    ${icon(name)}
  </button>`;
}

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
const dockItems = (toolbar: HTMLElement) => [
  ...toolbar.querySelectorAll<HTMLElement>("button:not(:disabled), select:not(:disabled)"),
];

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

// --- Panels ----------------------------------------------------------------------------------

/** A panel's collapse button: the chevron points where the panel goes. */
export function collapseButton(
  title: string,
  collapsed: boolean,
  onClick: () => void,
  direction: "up" | "left" | "right",
): TemplateResult {
  return iconButton("chevron-down", `${collapsed ? "Show" : "Hide"} ${title.toLowerCase()}`, onClick, {
    expanded: !collapsed,
    class: `collapse ${direction} ${collapsed ? "closed" : "open"}`,
  });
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

const focusables = (menu: HTMLElement) => [...menu.querySelectorAll<HTMLElement>(".menu-item, select, wa-slider")];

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

/** The More button of the phone-width dock and its menu: the tools that no longer fit. */
export function dockMore(
  items: MenuItem[],
  open: boolean,
  setOpen: (open: boolean) => void,
  id = "d-more",
): TemplateResult {
  const close = (root: HTMLElement) => {
    setOpen(false);
    root.querySelector<HTMLElement>(`#${id}`)?.focus();
  };
  return html`<span
    class="dock-more"
    @focusout=${(e: FocusEvent) => {
      if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node | null)) {
        setOpen(false);
      }
    }}
    @keydown=${(e: KeyboardEvent) => {
      const root = e.currentTarget as HTMLElement;
      if (e.key === "Escape") {
        close(root);
        return;
      }
      const menu = root.querySelector<HTMLElement>(".dock-menu");
      if (!menu) {
        return;
      }
      const list = focusables(menu);
      const at = list.indexOf(
        (document.activeElement as HTMLElement)?.closest<HTMLElement>(".menu-item, select, wa-slider") as HTMLElement,
      );
      const move: Record<string, number> = {
        ArrowDown: at + 1,
        ArrowUp: at < 0 ? list.length - 1 : at - 1,
        Home: 0,
        End: list.length - 1,
      };
      if (
        !(e.key in move) ||
        ((document.activeElement as HTMLElement)?.tagName === "WA-SLIDER" && (e.key === "Home" || e.key === "End"))
      ) {
        return;
      }
      e.preventDefault();
      list[(move[e.key] + list.length) % list.length]?.focus();
    }}
  >
    <button
      id=${id}
      type="button"
      class="dock-button"
      aria-label="More tools"
      aria-haspopup="menu"
      aria-expanded=${String(open)}
      @click=${() => setOpen(!open)}
      @keydown=${(e: KeyboardEvent) => {
        if (open || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) {
          // the open menu's keys are handled above
          return;
        }
        e.preventDefault();
        e.stopPropagation();
        const moreButton = e.currentTarget as HTMLElement;
        setOpen(true);
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            if (document.activeElement !== moreButton) {
              // another key has moved on already
              return;
            }
            const menu = moreButton.closest(".dock-more")?.querySelector<HTMLElement>(".dock-menu");
            if (menu) {
              focusables(menu)
                .at(e.key === "ArrowUp" ? -1 : 0)
                ?.focus();
            }
          }),
        );
      }}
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
