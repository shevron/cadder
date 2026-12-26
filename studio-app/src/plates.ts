// The print plates of the shown assembly: laid out on request, drawn from above, and
// downloaded as a zip of one STL per plate.

import { html, nothing, svg, type TemplateResult } from "lit";
import { platesUrl, type PlacedData, type PlatesData } from "./api";
import { required } from "./guards";
import type { Store } from "./store";
import { button, download, message } from "./ui";

function mm(value: number): string {
  return (Math.round(value * 10) / 10).toString();
}

/** The "Print plates" section of an assembly's information. */
export function renderPlates(store: Store): TemplateResult {
  const query = required(store.platesQuery(), "the assembly to lay out");
  const plates = store.currentPlates();
  const height = query.height !== null ? html`, up to ${mm(query.height)} mm high` : nothing;
  const setup = html`<p class="muted">
    Its printed parts on ${mm(query.bed[0])} × ${mm(query.bed[1])} mm beds${height}, ${mm(query.gap)} mm apart, plates
    by material and print profile (Settings).
  </p>`;
  if (!plates) {
    return html`<h3>Print plates</h3>
      ${setup}
      <p class="actions">
        ${button("Lay out print plates", { kind: "primary", small: true, onClick: () => void store.loadPlates() })}
      </p>`;
  }
  if (plates.error) {
    return html`<h3>Print plates</h3>
      ${setup}${message("danger", plates.error)}`;
  }
  if (!plates.data) {
    return html`<h3>Print plates</h3>
      ${setup}<wa-spinner></wa-spinner> laying out…`;
  }
  const data = plates.data;
  const count = data.plates.reduce((sum, plate) => sum + plate.parts.length, 0);
  return html`
    <h3>Print plates</h3>
    ${setup}
    <p>${count} parts on ${data.plates.length} ${data.plates.length === 1 ? "plate" : "plates"}.</p>
    <p class="actions">${download("Download STLs (zip)", platesUrl(query, "plates.zip"), { small: true })}</p>
    ${
      data.too_big.length
        ? message(
            "warning",
            `Too big for the printer: ${data.too_big.map((p) => `${p.name} (${p.size.map(mm).join(" × ")} mm)`).join(", ")}`,
          )
        : nothing
    }
    ${data.plates.map((plate, i) => renderPlate(store, data, plate, i + 1))}
  `;
}

/** A part's footprint on a bed `depth` deep. */
function footprint(store: Store, placed: PlacedData, depth: number): TemplateResult {
  return svg`<rect
    class="footprint"
    x=${placed.x}
    y=${depth - placed.y - placed.size[1]}
    width=${placed.size[0]}
    height=${placed.size[1]}
    @mouseenter=${() => store.highlightPart(placed.part)}
    @mouseleave=${() => store.highlightPart(null)}
  ><title>${placed.name}${placed.turned ? " (turned 90°)" : ""}</title></rect>`;
}

function renderPlate(
  store: Store,
  data: PlatesData,
  plate: PlatesData["plates"][number],
  number: number,
): TemplateResult {
  const [width, depth] = data.bed;
  const counts = new Map<string, number>();
  for (const placed of plate.parts) {
    counts.set(placed.name, (counts.get(placed.name) ?? 0) + 1);
  }
  // the bed seen from above: y up, as on the printer
  return html`
    <figure class="plate">
      <svg viewBox="0 0 ${width} ${depth}" role="img" aria-label="plate ${number}">
        <rect class="bed" width=${width} height=${depth}></rect>
        ${plate.parts.map((placed) => footprint(store, placed, depth))}
      </svg>
      <figcaption>
        <strong>plate_${number}.stl</strong
        >${plate.setup ? html` <span class="muted">(${plate.setup})</span>` : nothing}:
        ${[...counts]
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([name, n]) => `${n} × ${name}`)
          .join(", ")}
      </figcaption>
    </figure>
  `;
}
