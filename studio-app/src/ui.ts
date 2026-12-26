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
}

/** The Download button and its menu of file formats; `loading` while one of them is made. */
export function downloadMenu(
  items: DownloadItem[],
  loading: boolean,
  onSelect: (url: string) => void,
): TemplateResult {
  return html`<wa-dropdown
    class="ui-download"
    size="small"
    placement="top-start"
    @wa-select=${(e: CustomEvent<{ item: { value: string } }>) => onSelect(e.detail.item.value)}
  >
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
  options: SegmentedOptions = {},
): TemplateResult {
  const role = options.radio ? "radiogroup" : "group";
  return html`<div
    class="ui-segmented"
    role=${options.nav ? nothing : role}
    aria-label=${options.label ?? nothing}
    @keydown=${options.radio ? (e: KeyboardEvent) => segmentKey(e, segments, current, onSelect) : nothing}
  >
    ${segments.map((s) => segmentButton(s, s.value === current, () => onSelect(s.value), options))}
  </div>`;
}

export interface SegmentedOptions {
  nav?: boolean;
  label?: string;
  radio?: boolean;
}

function segmentButton<T extends string>(
  segment: Segment<T>,
  chosen: boolean,
  onClick: () => void,
  { nav, radio }: SegmentedOptions,
): TemplateResult {
  const tabStop = chosen ? "0" : "-1";
  return html`<button
    type="button"
    class="ui-segment"
    aria-current=${nav && chosen ? "page" : nothing}
    role=${radio ? "radio" : nothing}
    aria-checked=${radio ? String(chosen) : nothing}
    tabindex=${radio ? tabStop : nothing}
    aria-pressed=${nav || radio ? nothing : chosen}
    title=${segment.title ?? nothing}
    @click=${onClick}
  >
    ${segment.label}
  </button>`;
}

/** Arrow keys, Home and End choose another segment of a radiogroup, and the focus follows. */
function segmentKey<T extends string>(
  event: KeyboardEvent,
  segments: Segment<T>[],
  current: T,
  onSelect: (value: T) => void,
): void {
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
  const group = event.currentTarget as HTMLElement; // taken now: the event has none once it is handled
  onSelect(segments[next].value);
  requestAnimationFrame(() => group.querySelectorAll<HTMLElement>("[role=radio]")[next]?.focus());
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
