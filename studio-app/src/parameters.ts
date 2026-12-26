// The assembly's parameters: a small panel with a slider for each, at the bottom left of the 3D view.

import { html, nothing, type TemplateResult } from "lit";
import type { ParameterData } from "./api";
import { label } from "./labels";
import type { ShellLayout } from "./layout";
import type { Store } from "./store";
import { collapseButton, slider } from "./ui";

export function renderParameters(store: Store, layout: ShellLayout): TemplateResult | typeof nothing {
  const parameters = store.scene?.parameters;
  if (!parameters?.length || store.view.type !== "assembly") {
    return nothing;
  }
  const folded = layout.state.paramsCollapsed;
  const collapse = collapseButton("Parameters", folded, () => layout.toggleParams(), "left");
  return html`
    <section class="panel params ${folded ? "collapsed" : ""}" aria-label="Parameters">
      <div class="panel-head" ?hidden=${!folded}>
        <span class="panel-title chip-title">Parameters</span>
        ${folded ? collapse : nothing}
      </div>
      ${folded ? nothing : html`<span class="params-collapse">${collapse}</span>`}
      <div class="panel-body">
        ${parameters.map((p) => renderParameter(p, store.values[p.name], (value) => store.setValue(p.name, value)))}
      </div>
    </section>
  `;
}

/** A parameter's name, value and slider; `set` is the value the user gave it, if any. */
function renderParameter(p: ParameterData, set: number | undefined, onInput: (value: number) => void): TemplateResult {
  const value = set ?? p.value ?? p.default;
  const [min, max] = p.range ?? [p.default - 100, p.default + 100];
  return html`
    <label title=${p.description}>
      <span class="name">${label(p.name)}</span>
      <span class="value">${Number(value.toPrecision(4))} ${p.unit}</span>
      ${slider({ label: label(p.name), min, max, step: (max - min) / 200, value, onInput })}
    </label>
  `;
}
