// The single-file design diff report (`cadder diff --open`): the Changes tab alone, its data
// embedded in the page by cadder.diff.report. Built by vite.report.config.ts into one HTML file.

import "@awesome.me/webawesome/dist/styles/layers.css";
import "@awesome.me/webawesome/dist/styles/themes/default.css";
import "../design/tokens.css";
import "./wa-theme.css";
import "./style.css";
import "./ui.css";
import "./shell.css";
import "./theme";

import { CadderChanges } from "./changes";
import { type DiffData, DiffStore, revisionName } from "./diff";

function embedded(): DiffData | null {
  try {
    // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- cadder.diff.report wrote it, as diff.ts declares it
    return JSON.parse(document.getElementById("cadder-diff")?.textContent ?? "") as DiffData;
  } catch {
    return null; // not filled in (the template itself, or `npm run dev`)
  }
}

const data = embedded();
if (data) {
  document.title = `Design diff: ${revisionName(data.a)} → ${revisionName(data.b)}`;
}
const header = document.createElement("header");
header.className = "topbar";
header.innerHTML = `<span class="brand">cadder</span><span class="project">design diff</span>`;
const changes = new CadderChanges();
changes.className = "workspace";
changes.store = new DiffStore(data);
document.body.append(header, changes);
