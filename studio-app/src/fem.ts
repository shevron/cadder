// A part's FEM check in the information panel: the recorded verdict, whether it is still
// fresh, the latest result's criteria and pictures, and a button that runs the check again.

import { html, nothing, type TemplateResult } from "lit";
import { type CriterionData, femFileUrl, type FemJobData, type FemResultData, type FemState } from "./api";
import type { FemPicture, Store } from "./store";
import { badge, button, message, verdictTone } from "./ui";

function percent(value: number): string {
  return `${Math.round(value * 100)} %`;
}

/** The FEM section of a part's panel. */
export function renderFem(store: Store, partId: string): TemplateResult {
  const state = store.femState(partId);
  if (!state) {
    return html`<h3>FEM</h3>
      <p class="muted"><wa-spinner></wa-spinner> reading the verdict…</p>`;
  }
  if ("error" in state) {
    return html`<h3>FEM</h3>
      ${message("danger", state.error)}`;
  }
  if (state.unchecked !== null) {
    return html`<h3>FEM</h3>
      <p class="muted">No check: ${state.unchecked}.</p>`;
  }
  const name = state.checked_as;
  return html`
    <h3>FEM</h3>
    ${name !== state.part ? html`<p class="muted">Mirror image of ${name}: its check applies.</p>` : nothing}
    ${renderVerdict(state)} ${renderRun(store, state)}
    ${state.result ? renderResult(store, name, state.result) : renderNoResult(store, state)}
  `;
}

/** The recorded verdict and whether its inputs changed since. */
function renderVerdict(state: FemState): TemplateResult {
  const verdict = state.verdict;
  if (!verdict) {
    return html`<p class="fem-verdict">${badge("Never checked")}</p>`;
  }
  return html`
    <p class="fem-verdict">
      ${badge(verdict.verdict, verdictTone(verdict.verdict))}
      <span class="muted">${verdict.date}</span>
      ${freshness(state, verdict.stale)}
    </p>
  `;
}

/** "fresh", "stale: …" or "checking the geometry…" for a verdict or a result. */
function freshness(state: FemState, stale: string[]): TemplateResult {
  if (stale.length) {
    return badge(`Stale: ${stale.join(" and ")} changed`, "warning", "Run the check again: its inputs changed since");
  }
  if (state.geometry_error) {
    return badge("Geometry not compared", "neutral", state.geometry_error);
  }
  if (!state.geometry_checked) {
    return html`<span class="muted"><wa-spinner></wa-spinner> comparing the geometry…</span>`;
  }
  return badge("Up to date", "success", "The spec and the geometry are those that were checked");
}

/** The button that runs the check, and the running or last check's progress. */
function renderRun(store: Store, state: FemState): TemplateResult {
  const job = store.femJob;
  const name = state.checked_as;
  const mine = job.part === name;
  const running = job.state === "running";
  return html`
    <p class="actions">
      ${button(state.verdict ? "Run the check again" : "Run the check", {
        kind: isDue(state) ? "primary" : "secondary",
        small: true,
        disabled: running,
        loading: running && mine,
        title: `cadder fem ${name} --viz: the official check; updates the verdicts file`,
        onClick: () => void store.runFem(name),
      })}
      ${running && !mine ? html`<span class="muted">checking ${job.part}…</span>` : nothing}
    </p>
    ${running && mine ? message("info", html`Checking…${job.step ? html` <span class="muted">${job.step}</span>` : nothing}`) : nothing}
    ${!running && mine ? renderOutput(job) : nothing}
  `;
}

/** What the last check printed. */
function renderOutput(job: FemJobData): TemplateResult | typeof nothing {
  if (!job.output?.length) {
    return nothing;
  }
  const code = job.code ?? null;
  return html`<details class="fem-output" ?open=${job.code !== 0}>
    <summary>Output of the last check${code === null ? "" : ` (exit code ${code})`}</summary>
    <pre>${job.output.join("\n")}</pre>
  </details>`;
}

/** Whether a check of these inputs is due: there was none, or they changed since. */
function isDue(state: FemState): boolean {
  return !state.verdict || state.verdict.stale.length > 0 || (state.result?.stale.length ?? 0) > 0;
}

function renderNoResult(store: Store, state: FemState): TemplateResult | typeof nothing {
  const job = store.femJob;
  if (job.state === "finished" && job.part === state.checked_as) {
    return message("danger", "The last check left no result: see its output.");
  }
  if (!state.verdict) {
    return nothing;
  }
  return html`<p class="muted">
    No result here to show (results are not committed): run the check for its criteria and pictures.
  </p>`;
}

/** The criterion that comes closest to its limit, or goes the furthest over it. */
function governing(criteria: CriterionData[]): CriterionData | null {
  let top: CriterionData | null = null;
  for (const criterion of criteria) {
    if (top === null || criterion.utilization > top.utilization) {
      top = criterion;
    }
  }
  return top;
}

const RANK: Record<string, number> = { FAIL: 0, MARGINAL: 1, PASS: 2 }; // the failing criteria first

/** The latest result: its criteria, failed sanity checks, pictures and report. */
function renderResult(store: Store, name: string, result: FemResultData): TemplateResult {
  const top = governing(result.criteria);
  const failed = result.checks.filter((c) => !c.ok);
  const { baseline } = result;
  return html`
    <h4>
      Latest result: ${badge(result.status, verdictTone(result.status))}
      <span class="muted">${result.finished.replace("T", " ")}</span>
    </h4>
    ${result.stale.length ? renderStale(store, name, result.stale) : nothing}
    ${top ? html`<p class="muted">Governing: ${top.name} (${top.case}) at ${percent(top.utilization)}.</p>` : nothing}
    ${renderCriteria(result)}
    ${
      baseline.source
        ? html`<p class="muted fem-small">Change since ${baseline.source} (${baseline.status}).</p>`
        : nothing
    }
    ${failed.length ? renderFailedChecks(failed) : nothing} ${renderPictures(store, name, result)}
    <p class="fem-small">
      ${result.report ? html`<a href=${femFileUrl(name, "report.md", result.finished)} target="_blank">The full report</a>` : nothing}
      <span class="muted">${result.seconds} s</span>
    </p>
  `;
}

function renderStale(store: Store, name: string, stale: string[]): TemplateResult {
  const again = button("Run again", {
    kind: "ghost",
    small: true,
    disabled: store.femJob.state === "running",
    onClick: () => void store.runFem(name),
  });
  return message("warning", `Sources changed since this check (the ${stale.join(" and ")}).`, again);
}

/** The criteria, the failing and the most used first: as a table, and as blocks for a narrow panel. */
function renderCriteria(result: FemResultData): TemplateResult {
  const criteria = [...result.criteria].sort(
    (x, y) => (RANK[x.status] ?? 3) - (RANK[y.status] ?? 3) || y.utilization - x.utilization,
  );
  return html`<table class="fem-criteria ui-table">
      <tr>
        <th scope="col">Criterion</th>
        <th scope="col">Case</th>
        <th scope="col" class="num">Used</th>
        <th scope="col" class="num">Change</th>
      </tr>
      ${criteria.map((c) => criterionRow(c, changeOf(result, c)))}
    </table>
    <ul class="fem-blocks">
      ${criteria.map((c) => criterionBlock(c, changeOf(result, c)))}
    </ul>`;
}

function criterionRow(c: CriterionData, change: string): TemplateResult {
  return html`<tr title=${c.detail}>
    <td>${c.name}</td>
    <td>${c.case}</td>
    <td class="num">${badge(percent(c.utilization), verdictTone(c.status))}</td>
    <td class="num muted">${change}</td>
  </tr>`;
}

function criterionBlock(c: CriterionData, change: string): TemplateResult {
  return html`<li title=${c.detail}>
    <span class="fem-block-head"
      ><span>${c.name} <span class="muted">(${c.case})</span></span
      >${badge(percent(c.utilization), verdictTone(c.status))}</span
    >
    <span class="caption muted">${change ? `${change} since the baseline` : "no baseline"}</span>
  </li>`;
}

function renderFailedChecks(failed: FemResultData["checks"]): TemplateResult {
  return message(
    "danger",
    html`<strong>Sanity checks failed</strong>`,
    html`<ul>
      ${failed.map((c) => html`<li>${c.name}: ${c.detail}</li>`)}
    </ul>`,
  );
}

function renderPictures(store: Store, name: string, result: FemResultData): TemplateResult {
  const sheets = result.pictures.filter((p) => p.endsWith("_sheet.png"));
  return html`<div class="fem-grid">${sheets.map((path) => renderThumb(store, name, path, result))}</div>
    ${!sheets.length ? html`<p class="muted">No pictures: the check ran without them.</p>` : nothing}`;
}

function renderThumb(store: Store, name: string, path: string, result: FemResultData): TemplateResult {
  const version = result.finished;
  const pictures = result.pictures.filter((p) => p.endsWith(".png"));
  return html`<button
    type="button"
    class="fem-thumb"
    title="Show it large"
    @click=${() => store.showFemPicture({ name, path, version, pictures })}
  >
    <img src=${femFileUrl(name, path, version)} alt=${`${name}: ${caseOf(path)}`} />
    <span class="caption">${caseOf(path)}</span>
  </button>`;
}

function changeOf(result: FemResultData, c: CriterionData): string {
  const before = result.baseline.utilization?.[`${c.name} (${c.case})`];
  return before === undefined
    ? ""
    : `${c.utilization >= before ? "+" : "−"}${percent(Math.abs(c.utilization - before))}`;
}

function fileName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

/** The load case of a picture ("viz/push_sheet.png" → "push"). */
function caseOf(path: string): string {
  return fileName(path).replace(/_(sheet|utilization|hotspot|hotspot_rear|displacement)\.png$/, "");
}

/** A picture's file name in words ("viz/push_hotspot_rear.png" → "push hotspot rear"). */
function pictureLabel(path: string): string {
  return fileName(path)
    .replace(/\.png$/, "")
    .replace(/_/g, " ");
}

/** Show the next (1) or the previous (-1) of the pictures. */
function stepPicture(store: Store, by: 1 | -1): void {
  const shown = store.femPicture;
  if (!shown) {
    return;
  }
  const { pictures } = shown;
  const at = pictures.indexOf(shown.path);
  store.showFemPicture({ ...shown, path: pictures.at((at + by) % pictures.length) ?? shown.path });
}

function dialogKey(store: Store, e: KeyboardEvent): void {
  if (e.key === "ArrowLeft") {
    stepPicture(store, -1);
  } else if (e.key === "ArrowRight") {
    stepPicture(store, 1);
  }
}

/** The picture shown large, with the other pictures of the result to switch to. */
export function renderFemDialog(store: Store): TemplateResult {
  const shown = store.femPicture;
  return html`
    <wa-dialog
      class="fem-dialog"
      label=${shown ? `${shown.name}: ${pictureLabel(shown.path)}` : "FEM"}
      ?open=${shown !== null}
      @keydown=${(e: KeyboardEvent) => dialogKey(store, e)}
      @wa-after-hide=${(e: Event) => {
        if (e.target === e.currentTarget) {
          store.showFemPicture(null);
        }
      }}
    >
      ${shown ? renderPicture(store, shown) : nothing}
    </wa-dialog>
  `;
}

function renderPicture(store: Store, shown: FemPicture): TemplateResult {
  const { pictures } = shown;
  const only = pictures.length < 2;
  return html`
    <img
      src=${femFileUrl(shown.name, shown.path, shown.version)}
      alt=${`${shown.name}: ${pictureLabel(shown.path)}`}
    />
    <div class="fem-pictures">
      ${button(html`Previous`, { kind: "ghost", small: true, disabled: only, onClick: () => stepPicture(store, -1) })}
      <span class="caption muted">${pictures.indexOf(shown.path) + 1} of ${pictures.length}</span>
      ${button(html`Next`, { kind: "ghost", small: true, disabled: only, onClick: () => stepPicture(store, 1) })}
    </div>
  `;
}
