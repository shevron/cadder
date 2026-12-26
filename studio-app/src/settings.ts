// The settings popover under the cog: the color theme and what the print plates are laid out with.

import { html, type TemplateResult } from "lit";
import { tokenNumber } from "./layout";
import type { Store } from "./store";
import { button, field, segmented } from "./ui";

/** A length in mm that the user can set. */
interface LengthField {
  key: string; // of its error
  label: string;
  hideLabel?: boolean;
  value: string;
  valid: (value: number) => boolean;
  problem: string; // what to do about a value that isn't valid
  onChange: (text: string) => void;
}

/** Whether a popover event is about the popover itself, not one inside it. */
function isOwn(e: Event): boolean {
  return e.target === e.currentTarget;
}

function positive(value: number): boolean {
  return value > 0;
}

/** A setting's title and the button that takes it back to its default. */
function groupHead(title: string, resetText: string, atDefault: boolean, reset: () => void): TemplateResult {
  const content = html`<span class="ui-icon reset" aria-hidden="true"></span>${resetText}`;
  return html` <div class="group-head">
    <h3>${title}</h3>
    ${button(content, { kind: "ghost", small: true, disabled: atDefault, onClick: reset })}
  </div>`;
}

/** The popover sits popover-gap below the top bar: from the cog's bottom edge that is the bar's remaining height
 * plus the gap. */
function popoverDistance(): number {
  return (tokenNumber("--topbar-h") - tokenNumber("--control-h-sm")) / 2 + tokenNumber("--popover-gap");
}

/** The popover and its state. ``changed`` runs when it needs ``host``, the element it is in, to render again. */
export class SettingsPopover {
  open = false;
  private errors: Record<string, string> = {}; // by field: what is wrong with the text in it

  constructor(
    private readonly store: Store,
    private readonly host: () => HTMLElement,
    private readonly changed: () => void,
  ) {}

  render(): TemplateResult {
    return html`
      <wa-popover
        id="settings-popover"
        class="settings-popover"
        for="settings-cog"
        placement="bottom-end"
        distance=${popoverDistance()}
        ?open=${this.open}
        @wa-show=${(e: Event) => isOwn(e) && this.setOpen(true)}
        @wa-after-show=${() => this.focus("#settings-popover [aria-checked='true'], #settings-popover input")}
        @wa-hide=${(e: Event) => isOwn(e) && this.setOpen(false)}
        @wa-after-hide=${(e: Event) => isOwn(e) && this.closed()}
      >
        <div class="settings" aria-label="Settings" role="group">
          <div class="group-head"><h3>Appearance</h3></div>
          ${segmented(
            [
              { value: "light", label: "Light" },
              { value: "dark", label: "Dark" },
              { value: "system", label: "System" },
            ] as const,
            this.store.settings.theme,
            (value) => this.store.setTheme(value),
            { radio: true, label: "Color theme" },
          )}
          ${this.renderBed()} ${this.renderHeight()} ${this.renderGap()}
        </div>
      </wa-popover>
    `;
  }

  private focus(selector: string): void {
    this.host().querySelector<HTMLElement>(selector)?.focus();
  }

  private setOpen(open: boolean): void {
    this.open = open;
    this.changed();
  }

  private closed(): void {
    this.errors = {}; // an invalid value is gone: the fields show the stored values again
    this.changed();
    this.focus("#settings-cog");
  }

  private renderBed(): TemplateResult {
    const { store } = this;
    return html`${groupHead("Print bed", "Use the project's default", store.settings.bedMm === null, () => store.updateSettings({ bedMm: null }))}
      <div class="bed">${this.bedField(0)} ${this.bedField(1)}</div>
      <p class="muted hint">
        The project's default: ${store.project?.settings.bed_mm.join(" × ")} mm. Used for the print plates.
      </p>`;
  }

  /** The bed's width (0) or depth (1). */
  private bedField(index: 0 | 1): TemplateResult {
    return this.lengthField({
      key: index === 0 ? "bedX" : "bedY",
      label: index === 0 ? "x" : "y",
      value: String(this.store.bed()[index]),
      valid: positive,
      problem: "Enter a size above 0.",
      onChange: (text) => this.setBed(index, Number(text)),
    });
  }

  private setBed(index: 0 | 1, value: number): void {
    const bedMm: [number, number] = [...this.store.bed()];
    bedMm[index] = value;
    if (bedMm.every(positive)) {
      this.store.updateSettings({ bedMm });
    }
  }

  private renderHeight(): TemplateResult {
    const { store } = this;
    const projects = store.project?.settings.height_mm;
    const reset = projects ? "Use the project's default" : "Clear";
    return html`${groupHead("Largest print height", reset, store.settings.heightMm === null, () => store.updateSettings({ heightMm: null }))}
      <div class="bed">
        ${this.lengthField({
          key: "height",
          label: "Largest print height",
          hideLabel: true,
          value: String(store.height() ?? ""),
          valid: positive,
          problem: "Enter a height above 0, or leave it empty.",
          onChange: (text) => this.setHeight(text === "" ? null : Number(text)),
        })}
      </div>
      <p class="muted hint">
        Empty: not checked. The project's default: ${projects ? `${projects} mm` : "not set"}.
      </p>`;
  }

  private setHeight(heightMm: number | null): void {
    if (heightMm === null || heightMm > 0) {
      this.store.updateSettings({ heightMm });
    }
  }

  private renderGap(): TemplateResult {
    const { store } = this;
    return html`${groupHead("Gap between parts", "Reset to 5 mm", store.settings.gapMm === 5, () => store.updateSettings({ gapMm: 5 }))}
      <div class="bed">
        ${this.lengthField({
          key: "gap",
          label: "Gap between parts",
          hideLabel: true,
          value: String(store.settings.gapMm),
          valid: (value) => value >= 0,
          problem: "Enter a gap of 0 or more.",
          onChange: (text) => this.setGap(Number(text)),
        })}
      </div>
      <p class="muted hint">Between parts on a print plate. Kept in this browser.</p>`;
  }

  private setGap(gapMm: number): void {
    if (gapMm >= 0) {
      this.store.updateSettings({ gapMm });
    }
  }

  /** A field for a length: its value is checked when the user leaves it. */
  private lengthField({ key, label, hideLabel, value, valid, problem, onChange }: LengthField): TemplateResult {
    return field({
      label,
      hideLabel,
      unit: "mm",
      number: true,
      value,
      error: this.errors[key],
      onChange,
      onBlur: (text) => this.check(key, text === "" || valid(Number(text)), problem),
    });
  }

  private check(key: string, ok: boolean, problem: string): void {
    if (ok) {
      delete this.errors[key];
    } else {
      this.errors[key] = problem;
    }
    this.changed();
  }
}
