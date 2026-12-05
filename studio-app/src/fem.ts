// A part's FEM check in the information panel: the recorded verdict, whether it is still
// fresh, the latest result's criteria and pictures, and a button that runs the check again.

import { html, nothing, type TemplateResult } from "lit";
import { femFileUrl, type FemResultData, type FemState } from "./api";
import type { Store } from "./store";

const percent = (value: number) => `${Math.round(value * 100)} %`;

/** The FEM section of a part's panel. */
export function renderFem(store: Store, partId: string): TemplateResult {
  const state = store.femState(partId);
  if (!state) return html`<h3>FEM</h3><p class="muted"><wa-spinner></wa-spinner> reading the verdict…</p>`;
  if ("error" in state) return html`<h3>FEM</h3><p class="fem-error">${state.error}</p>`;
  if (state.unchecked !== null) return html`<h3>FEM</h3><p class="muted">No check: ${state.unchecked}.</p>`;
  const name = state.checked_as;
  return html`
    <h3>FEM</h3>
    ${name !== state.part ? html`<p class="muted">Mirror image of ${name}: its check applies.</p>` : nothing}
    ${renderVerdict(state)}
    ${renderRun(store, state)}
    ${state.result ? renderResult(store, name, state.result) : renderNoResult(store, state)}
  `;
}

/** The recorded verdict and whether its inputs changed since. */
function renderVerdict(state: FemState): TemplateResult {
  const verdict = state.verdict;
  if (!verdict) return html`<p class="fem-verdict"><span class="fem-status none">never checked</span></p>`;
  return html`
    <p class="fem-verdict">
      <span class="fem-status ${verdict.verdict}">${verdict.verdict}</span>
      <span class="muted">${verdict.date}</span>
      ${freshness(state, verdict.stale)}
    </p>
  `;
}

/** "fresh", "stale: …" or "checking the geometry…" for a verdict or a result. */
function freshness(state: FemState, stale: string[]): TemplateResult {
  if (stale.length) {
    return html`<span class="fem-fresh stale" title="Run the check again: its inputs changed since">
      stale: ${stale.join(" and ")} changed</span>`;
  }
  if (state.geometry_error) {
    return html`<span class="fem-fresh unknown" title=${state.geometry_error}>geometry not compared</span>`;
  }
  if (!state.geometry_checked) {
    return html`<span class="fem-fresh unknown"><wa-spinner></wa-spinner> comparing the geometry…</span>`;
  }
  return html`<span class="fem-fresh fresh" title="The spec and the geometry are those that were checked">fresh</span>`;
}

/** The button that runs the check, and the running or last check's progress. */
function renderRun(store: Store, state: FemState): TemplateResult {
  const job = store.femJob;
  const name = state.checked_as;
  const mine = job.part === name;
  const running = job.state === "running";
  const stale = !state.verdict || state.verdict.stale.length > 0 || (state.result?.stale.length ?? 0) > 0;
  return html`
    <p class="actions">
      <wa-button
        size="s"
        variant=${stale ? "brand" : "neutral"}
        ?disabled=${running}
        ?loading=${running && mine}
        title=${`cadder fem ${name} --viz: the official check; updates the verdicts file`}
        @click=${() => void store.runFem(name)}
      >${state.verdict ? "Run the check again" : "Run the check"}</wa-button>
      ${running && !mine ? html`<span class="muted">checking ${job.part}…</span>` : nothing}
    </p>
    ${running && mine ? html`<p class="muted fem-step">${job.step}</p>` : nothing}
    ${!running && mine && job.output?.length
      ? html`<details class="fem-output" ?open=${job.code !== 0}>
          <summary>Output of the last check${job.code === null || job.code === undefined ? "" : ` (exit code ${job.code})`}</summary>
          <pre>${job.output.join("\n")}</pre>
        </details>`
      : nothing}
  `;
}

function renderNoResult(store: Store, state: FemState): TemplateResult | typeof nothing {
  const job = store.femJob;
  if (job.state === "finished" && job.part === state.checked_as) {
    return html`<p class="fem-error">The last check left no result: see its output.</p>`;
  }
  if (!state.verdict) return nothing;
  return html`<p class="muted">No result here to show (results are not committed): run the check for its criteria and pictures.</p>`;
}

/** The latest result: its criteria, failed sanity checks, pictures and report. */
function renderResult(store: Store, name: string, result: FemResultData): TemplateResult {
  const top = result.criteria.reduce<FemResultData["criteria"][number] | null>(
    (best, c) => (best === null || c.utilization > best.utilization ? c : best),
    null,
  );
  const failed = result.checks.filter((c) => !c.ok);
  const sheets = result.pictures.filter((p) => p.endsWith("_sheet.png"));
  const version = result.finished;
  return html`
    <h4>
      Latest result: <span class="fem-status ${result.status}">${result.status}</span>
      <span class="muted">${result.finished.replace("T", " ")}</span>
    </h4>
    ${result.stale.length
      ? html`<p class="fem-fresh stale">Made from an older ${result.stale.join(" and ")}.</p>`
      : nothing}
    ${top ? html`<p class="muted">Governing: ${top.name} (${top.case}) at ${percent(top.utilization)}.</p>` : nothing}
    <table class="fem-criteria">
      <tr><th>Criterion</th><th>Case</th><th class="num">Used</th><th>Change</th></tr>
      ${result.criteria.map((c) => {
        const before = result.baseline.utilization?.[`${c.name} (${c.case})`];
        const change = before === undefined ? "" : `${c.utilization >= before ? "+" : "−"}${percent(Math.abs(c.utilization - before))}`;
        return html`<tr title=${c.detail}>
          <td>${c.name}</td>
          <td>${c.case}</td>
          <td class="num"><span class="fem-used ${c.status}">${percent(c.utilization)}</span></td>
          <td class="num muted">${change}</td>
        </tr>`;
      })}
    </table>
    ${result.baseline.source
      ? html`<p class="muted fem-small">Change since ${result.baseline.source} (${result.baseline.status}).</p>`
      : nothing}
    ${failed.length
      ? html`<wa-callout variant="danger"><strong>Sanity checks failed</strong>
          <ul>${failed.map((c) => html`<li>${c.name}: ${c.detail}</li>`)}</ul></wa-callout>`
      : nothing}
    ${sheets.map(
      (path) => html`<figure class="fem-sheet">
        <img
          src=${femFileUrl(name, path, version)}
          alt=${`${name}: ${caseOf(path)}`}
          title="Show it large"
          @click=${() => store.showFemPicture({ name, path, version, pictures: result.pictures.filter((p) => p.endsWith(".png")) })}
        />
        <figcaption>${caseOf(path)}</figcaption>
      </figure>`,
    )}
    ${!sheets.length ? html`<p class="muted">No pictures: the check ran without them.</p>` : nothing}
    <p class="fem-small">
      ${result.report ? html`<a href=${femFileUrl(name, "report.md", version)} target="_blank">The full report</a>` : nothing}
      <span class="muted">${result.seconds} s</span>
    </p>
  `;
}

/** The load case of a picture ("viz/push_sheet.png" → "push"). */
function caseOf(path: string): string {
  return path.split("/").pop()!.replace(/_(sheet|utilization|hotspot|hotspot_rear|displacement)\.png$/, "");
}

/** The picture shown large, with the other pictures of the result to switch to. */
export function renderFemDialog(store: Store): TemplateResult {
  const shown = store.femPicture;
  const label = (path: string) => path.split("/").pop()!.replace(/\.png$/, "").replace(/_/g, " ");
  return html`
    <wa-dialog
      class="fem-dialog"
      label=${shown ? `${shown.name}: ${label(shown.path)}` : "FEM"}
      ?open=${shown !== null}
      @wa-after-hide=${(e: Event) => {
        if (e.target === e.currentTarget) store.showFemPicture(null);
      }}
    >
      ${shown
        ? html`
            <nav class="fem-pictures">
              ${shown.pictures.map(
                (path) => html`<button class=${path === shown.path ? "on" : ""} @click=${() => store.showFemPicture({ ...shown, path })}>
                  ${label(path)}
                </button>`,
              )}
            </nav>
            <img src=${femFileUrl(shown.name, shown.path, shown.version)} alt=${label(shown.path)} />
          `
        : nothing}
    </wa-dialog>
  `;
}
