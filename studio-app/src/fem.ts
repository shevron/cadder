// A part's FEM check in the information panel: the recorded verdict, whether it is still
// fresh, the latest result's criteria and pictures, and a button that runs the check again.

import { html, nothing, type TemplateResult } from "lit";
import { type CriterionData, femFileUrl, type FemResultData, type FemState } from "./api";
import type { Store } from "./store";
import { badge, button, message, verdictTone } from "./ui";

const percent = (value: number) => `${Math.round(value * 100)} %`;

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
  const stale = !state.verdict || state.verdict.stale.length > 0 || (state.result?.stale.length ?? 0) > 0;
  return html`
    <p class="actions">
      ${button(state.verdict ? "Run the check again" : "Run the check", {
        kind: stale ? "primary" : "secondary",
        small: true,
        disabled: running,
        loading: running && mine,
        title: `cadder fem ${name} --viz: the official check; updates the verdicts file`,
        onClick: () => void store.runFem(name),
      })}
      ${running && !mine ? html`<span class="muted">checking ${job.part}…</span>` : nothing}
    </p>
    ${running && mine ? message("info", html`Checking…${job.step ? html` <span class="muted">${job.step}</span>` : nothing}`) : nothing}
    ${
      !running && mine && job.output?.length
        ? html`<details class="fem-output" ?open=${job.code !== 0}>
            <summary>
              Output of the last check${job.code === null || job.code === undefined ? "" : ` (exit code ${job.code})`}
            </summary>
            <pre>${job.output.join("\n")}</pre>
          </details>`
        : nothing
    }
  `;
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

/** The latest result: its criteria, failed sanity checks, pictures and report. */
function renderResult(store: Store, name: string, result: FemResultData): TemplateResult {
  const top = governing(result.criteria);
  const failed = result.checks.filter((c) => !c.ok);
  const rank: Record<string, number> = { FAIL: 0, MARGINAL: 1, PASS: 2 }; // the failing ones first
  const criteria = [...result.criteria].sort(
    (x, y) => (rank[x.status] ?? 3) - (rank[y.status] ?? 3) || y.utilization - x.utilization,
  );
  const sheets = result.pictures.filter((p) => p.endsWith("_sheet.png"));
  const version = result.finished;
  return html`
    <h4>
      Latest result: ${badge(result.status, verdictTone(result.status))}
      <span class="muted">${result.finished.replace("T", " ")}</span>
    </h4>
    ${
      result.stale.length
        ? message(
            "warning",
            `Sources changed since this check (the ${result.stale.join(" and ")}).`,
            button("Run again", {
              kind: "ghost",
              small: true,
              disabled: store.femJob.state === "running",
              onClick: () => void store.runFem(name),
            }),
          )
        : nothing
    }
    ${top ? html`<p class="muted">Governing: ${top.name} (${top.case}) at ${percent(top.utilization)}.</p>` : nothing}
    <table class="fem-criteria ui-table">
      <tr>
        <th scope="col">Criterion</th>
        <th scope="col">Case</th>
        <th scope="col" class="num">Used</th>
        <th scope="col" class="num">Change</th>
      </tr>
      ${criteria.map(
        (c) =>
          html`<tr title=${c.detail}>
            <td>${c.name}</td>
            <td>${c.case}</td>
            <td class="num">${badge(percent(c.utilization), verdictTone(c.status))}</td>
            <td class="num muted">${changeOf(result, c)}</td>
          </tr>`,
      )}
    </table>
    <ul class="fem-blocks">
      ${criteria.map(
        (c) =>
          html`<li title=${c.detail}>
            <span class="fem-block-head"
              ><span>${c.name} <span class="muted">(${c.case})</span></span
              >${badge(percent(c.utilization), verdictTone(c.status))}</span
            >
            <span class="caption muted"
              >${changeOf(result, c) ? `${changeOf(result, c)} since the baseline` : "no baseline"}</span
            >
          </li>`,
      )}
    </ul>
    ${
      result.baseline.source
        ? html`<p class="muted fem-small">Change since ${result.baseline.source} (${result.baseline.status}).</p>`
        : nothing
    }
    ${
      failed.length
        ? message(
            "danger",
            html`<strong>Sanity checks failed</strong>`,
            html`<ul>
              ${failed.map((c) => html`<li>${c.name}: ${c.detail}</li>`)}
            </ul>`,
          )
        : nothing
    }
    <div class="fem-grid">
      ${sheets.map(
        (path) =>
          html`<button
            type="button"
            class="fem-thumb"
            title="Show it large"
            @click=${() => store.showFemPicture({ name, path, version, pictures: result.pictures.filter((p) => p.endsWith(".png")) })}
          >
            <img src=${femFileUrl(name, path, version)} alt=${`${name}: ${caseOf(path)}`} />
            <span class="caption">${caseOf(path)}</span>
          </button>`,
      )}
    </div>
    ${!sheets.length ? html`<p class="muted">No pictures: the check ran without them.</p>` : nothing}
    <p class="fem-small">
      ${result.report ? html`<a href=${femFileUrl(name, "report.md", version)} target="_blank">The full report</a>` : nothing}
      <span class="muted">${result.seconds} s</span>
    </p>
  `;
}

function changeOf(result: FemResultData, c: CriterionData): string {
  const before = result.baseline.utilization?.[`${c.name} (${c.case})`];
  return before === undefined
    ? ""
    : `${c.utilization >= before ? "+" : "−"}${percent(Math.abs(c.utilization - before))}`;
}

/** The load case of a picture ("viz/push_sheet.png" → "push"). */
function caseOf(path: string): string {
  return path
    .split("/")
    .pop()!
    .replace(/_(sheet|utilization|hotspot|hotspot_rear|displacement)\.png$/, "");
}

/** The picture shown large, with the other pictures of the result to switch to. */
export function renderFemDialog(store: Store): TemplateResult {
  const shown = store.femPicture;
  const label = (path: string) =>
    path
      .split("/")
      .pop()!
      .replace(/\.png$/, "")
      .replace(/_/g, " ");
  const step = (by: number) => {
    if (!shown) {
      return;
    }
    const at = shown.pictures.indexOf(shown.path);
    store.showFemPicture({
      ...shown,
      path: shown.pictures[(at + by + shown.pictures.length) % shown.pictures.length],
    });
  };
  return html`
    <wa-dialog
      class="fem-dialog"
      label=${shown ? `${shown.name}: ${label(shown.path)}` : "FEM"}
      ?open=${shown !== null}
      @keydown=${(e: KeyboardEvent) => {
        if (e.key === "ArrowLeft") {
          step(-1);
        } else if (e.key === "ArrowRight") {
          step(1);
        }
      }}
      @wa-after-hide=${(e: Event) => {
        if (e.target === e.currentTarget) {
          store.showFemPicture(null);
        }
      }}
    >
      ${
        shown
          ? html`
              <img
                src=${femFileUrl(shown.name, shown.path, shown.version)}
                alt=${`${shown.name}: ${label(shown.path)}`}
              />
              <div class="fem-pictures">
                ${button(html`Previous`, { kind: "ghost", small: true, disabled: shown.pictures.length < 2, onClick: () => step(-1) })}
                <span class="caption muted"
                  >${shown.pictures.indexOf(shown.path) + 1} of ${shown.pictures.length}</span
                >
                ${button(html`Next`, { kind: "ghost", small: true, disabled: shown.pictures.length < 2, onClick: () => step(1) })}
              </div>
            `
          : nothing
      }
    </wa-dialog>
  `;
}
