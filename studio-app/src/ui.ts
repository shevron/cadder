// The shared UI primitives as Lit template helpers (light DOM, styled by ui.css; the spec is
// studio-app/design/components.md): Button, Toggle, SegmentedControl, StatusBadge, Message, Slider, Select, Checkbox
// and TextField.
// Importing this module also loads the Web Awesome components they use, so the studio and the
// single-file report get them the same way.

import "@awesome.me/webawesome/dist/components/button/button.js";
import "@awesome.me/webawesome/dist/components/checkbox/checkbox.js";
import "@awesome.me/webawesome/dist/components/input/input.js";
import "@awesome.me/webawesome/dist/components/slider/slider.js";
import "@awesome.me/webawesome/dist/components/spinner/spinner.js";
import { html, nothing, type TemplateResult } from "lit";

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
  const [variant, appearance] = { primary: ["brand", "accent"], secondary: ["neutral", "outlined"], ghost: ["neutral", "plain"] }[kind];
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
export function download(text: string, href: string, options: Omit<ButtonOptions, "href" | "download"> = {}): TemplateResult {
  return button(text, { ...options, href, download: true });
}

// --- Toggle ----------------------------------------------------------------------------------

/** A button that is on or off (`aria-pressed`): the panel variant, `accent-soft` when on. */
export function toggle(text: string, pressed: boolean, onClick: () => void, title?: string): TemplateResult {
  return html`<button type="button" class="ui-toggle" aria-pressed=${pressed} title=${title ?? nothing} @click=${onClick}>${text}</button>`;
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
  select: (value: T) => void,
  options: { nav?: boolean; label?: string } = {},
): TemplateResult {
  return html`<div class="ui-segmented" role=${options.nav ? nothing : "group"} aria-label=${options.label ?? nothing}>
    ${segments.map(
      (segment) => html`<button
        type="button"
        class="ui-segment"
        aria-current=${options.nav && segment.value === current ? "page" : nothing}
        aria-pressed=${options.nav ? nothing : segment.value === current}
        title=${segment.title ?? nothing}
        @click=${() => select(segment.value)}
      >${segment.label}</button>`,
    )}
  </div>`;
}

// --- StatusBadge -----------------------------------------------------------------------------

export type Tone = "neutral" | "accent" | "printed" | "success" | "warning" | "danger";

/** A short state: words on a soft fill (the `on-*-soft` partner as text). */
export function badge(text: string, tone: Tone = "neutral", title?: string): TemplateResult {
  return html`<span class="ui-badge ${tone}" title=${title ?? nothing}>${text}</span>`;
}

/** The tone of a FEM verdict (PASS, MARGINAL, FAIL). */
export function verdictTone(verdict: string): Tone {
  return verdict === "PASS" ? "success" : verdict === "MARGINAL" ? "warning" : verdict === "FAIL" ? "danger" : "neutral";
}

const SIGNS: Record<string, [string, string]> = { added: ["+", "added"], removed: ["−", "removed"], modified: ["~", "modified"] };

/** A change type: a sign badge (+ added, − removed, ~ modified) and its word. Other states
 * (unchanged, error) are plain badges. */
export function changeBadge(status: string, text = status): TemplateResult {
  const kind = status === "changed" || status === "moved" ? "modified" : status;
  const sign = SIGNS[kind];
  if (!sign) return badge(text, status === "error" ? "danger" : "neutral");
  return html`<span class="ui-change"><span class="ui-sign ${sign[1]}" aria-hidden="true">${sign[0]}</span>${text}</span>`;
}

// --- Message ---------------------------------------------------------------------------------


/** An error, warning, success or note: an icon and a sentence on a soft fill. Longer detail
 * (a traceback) goes in as extra content. */
export function message(tone: "danger" | "warning" | "success" | "info", content: TemplateResult | string, extra: TemplateResult | typeof nothing = nothing): TemplateResult {
  return html`<div class="ui-message ${tone}" role=${tone === "danger" ? "alert" : "status"}>
    <span class="ui-message-icon" aria-hidden="true"></span>
    <div class="ui-message-body"><div>${content}</div>${extra}</div>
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
  return html`<wa-checkbox class="ui-checkbox" size="small" .checked=${checked} @change=${(e: Event) => onChange((e.target as HTMLInputElement).checked)}>${label}</wa-checkbox>`;
}

// --- TextField -------------------------------------------------------------------------------

export interface FieldOptions {
  label: string; // visible, above the field; never carries the unit
  value: string;
  unit?: string; // a suffix inside the field
  number?: boolean;
  hint?: string;
  onChange: (value: string) => void;
}

/** A single-line input with a visible label and the unit as a suffix inside (`wa-input`). */
export function field(o: FieldOptions): TemplateResult {
  return html`<wa-input
    class="ui-field ${o.number ? "number" : ""}"
    type=${o.number ? "number" : "text"}
    label=${o.label}
    hint=${o.hint ?? ""}
    .value=${o.value}
    @change=${(e: Event) => o.onChange((e.target as HTMLInputElement).value)}
    >${o.unit ? html`<span slot="end" class="ui-unit">${o.unit}</span>` : nothing}</wa-input>`;
}
