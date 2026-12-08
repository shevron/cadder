# cadder studio: frontend audit

Read-only audit of the web interface (`cadder studio`), 2026-12-07, branch `fem-memory-budget`
(HEAD `ff3d9fa`). No source, dependency or config file was changed; the only additions are this
report and `docs/audit/screenshots/`.

Legend: **[V]** verified (ran it, measured it, counted it); **[I]** inferred from reading code.
Paths are relative to the repository root; `studio-app/src/` is abbreviated `src/` below.

## Summary

- The "frontend" is one app, **cadder studio**, in `studio-app/`: Vite 8 + TypeScript 7 + **Lit 3** (light DOM, no router, no framework store) + **Web Awesome 3** (UI kit) + **three.js**. ~4,100 lines. [V]
- Two builds: the studio page, and `report.html`, a single-file standalone page of the Changes tab (the design-diff report). [V] `studio-app/package.json:9`
- Screens: **Browse** (tree / 3D viewport / info panel), **Changes** (revision diff), **Settings** (full-page overlay), plus an FEM-picture dialog. Hash-routed. [V]
- Styling is **one hand-written 782-line `style.css`** over Web Awesome's default theme. Web Awesome tokens are loaded but the app's own CSS uses just 1 `var(--…)`; ~37 distinct hex colors, no spacing/radius scale. [V]
- Light theme only (`color-scheme: light` is hard-coded); the 3D scene colors are hard-coded in TypeScript. [V]
- No component library of its own: buttons, selects and tabs are native elements styled by ~4 unrelated CSS rules; there are 3 different "button" looks plus Web Awesome's. [V]
- Accessibility is thin: 1 `aria-label`, 1 `tabindex`, no media queries, no responsive layout; at 375 px the layout is broken. [V]
- No frontend tests, linter or formatter; only `tsc --noEmit`. Server API is tested in Python (`tests/test_studio.py`). [V]
- Redesign is feasible: the visuals are concentrated in `style.css` + `render*` template functions. Hard limits: the WebGL viewport and tree/split-panel from Web Awesome. See "Redesign Constraints".
- Screenshots were captured from the running app on the fixture project (7 images, `docs/audit/screenshots/`).

## Stack and Commands

| Item | Finding | Evidence |
|---|---|---|
| Framework | Lit 3.3 web components; two custom elements: `<cadder-studio>` (`src/main.ts:27`), `<cadder-changes>` (`src/changes.ts:40`). Both use `createRenderRoot() { return this; }`, i.e. **light DOM**, so global CSS styles everything. [V] | `package.json`, `src/main.ts:41` |
| Language | TypeScript, `strict`, `noUnusedLocals/Parameters`, target ES2022 [V] | `studio-app/tsconfig.json` |
| Build | Vite 8; `base: "./"`; output goes **outside** the app into the Python package `src/cadder/studio/static/` (git-ignored, 1.6 MB, JS bundle 942 KB). Second config builds `report.html` with `vite-plugin-singlefile` [V] | `vite.config.ts`, `vite.report.config.ts`, `.gitignore:13` |
| Package manager | npm (`package-lock.json`); Node v26 on this machine [V] | |
| Libraries | `lit`, `three@0.187`, `@awesome.me/webawesome@3.15` (components + theme) [V] | `package.json:12-16` |
| Backend | Python FastAPI app served by uvicorn on 127.0.0.1:8766; extra `studio` in `pyproject.toml` [V] | `src/cadder/studio/server.py`, `pyproject.toml` |
| Dev server | `cd studio-app && npm run dev` (Vite hot reload, `/api` proxied to a running `cadder studio`, override with `CADDER_STUDIO_URL`) [V] | `vite.config.ts:11-14`, `README.md:178` |
| Production build | `make studio` (= `cd studio-app && npm ci && npm run build`; build = `tsc --noEmit && vite build && vite build -c vite.report.config.ts`) [V] | `Makefile:51-52`, `package.json:8` |
| Run | `make studio-run` (fixture project) or `cadder studio [--port 8766] [--no-open]`; `.claude/launch.json` has a `studio` entry. I ran it that way, no credentials or external services needed. [V] | `Makefile:54-55`, `.claude/launch.json` |
| Typecheck | `npm run typecheck` [V]. **No ESLint, Prettier, Vitest, Playwright config in the repo** [V: `git ls-files` has none]. |
| Tests | Python only: `tests/test_studio.py` (233 lines, API with `static_dir=None`). Nothing exercises the page. [V] | `tests/test_studio.py:25` |
| CI | `.github/workflows/ci.yml` exists; whether it builds `studio-app` was not checked. [open] | |

### Layout of the frontend code (`studio-app/`)

```
index.html                  mounts <cadder-studio>, loads src/main.ts
report.html                 entry of the single-file diff report
src/main.ts      (362)      the shell: header/tabs, layout, toolbar, parameter sliders, Settings, error box
src/style.css    (782)      ALL app styles
src/store.ts     (400)      Store (EventTarget): view, selection, scene, settings, FEM state, polling
src/api.ts       (301)      typed fetch client + response types (api.*)
src/tree.ts      (146)      left panel: assembly/part tree (wa-tree)
src/info.ts      (136)      right panel: assembly info + BOM, part info, connections, handles
src/fem.ts       (181)      FEM verdict/criteria/pictures section + picture dialog
src/plates.ts     (72)      print-plate layout (SVG) section
src/viewer.ts    (502)      three.js viewport for Browse
src/changes.ts   (512)      Changes tab (`<cadder-changes>`): picker, list, toolbar, details
src/diff.ts      (208)      DiffStore: revisions, compare job, data decoding
src/diffviewer.ts(362)      three.js viewport for Changes (multi-pass modes)
src/report.ts     (28)      entry of the standalone report
```

### Frontend ↔ backend [V]

- Plain `fetch` JSON client `api.*` in `src/api.ts` (routes in `src/cadder/studio/server.py:106-209`): `/api/project`, `/api/assembly/{name}` (scene with parameter `values`), `/plates`, `/plates.zip`, `/bom.csv`, `/api/part/{id}` (+`/mesh`, `/stl`, `/fem`), `/api/fem/*` (run check, files), `/api/revisions`, `/api/diff` (POST start, GET status/data), `/api/status`, `/api/reload`.
- **No websockets.** Live state is **polling**: `/api/status` every 2 s (`src/store.ts:82`), FEM job every 1 s while running (`store.ts:233`), diff job similarly.
- State: a hand-rolled `Store extends EventTarget` (`src/store.ts:34`); views call `requestUpdate()` on its `change` event. Routing lives in `location.hash` (`#/assembly/<name>/<node path>?<param>=<value>` or `#/part/<id>`, `store.ts:283-316`). Settings in `localStorage["cadder-studio-settings"]` (`store.ts:31`). The active tab (Browse/Changes/Settings) is **not** in the URL (`main.ts:32`).

## Screens and Flows

Skeleton (all [V], screenshots 01–07):

```
┌ header.top: brand · project name · tabs [Browse|Changes|Settings] · (building… / Sources changed [Reload]) ┐
├ wa-split-panel (300 px start) ─────────────────────────────────────────────────────────────────────────┤
│ aside.left            │ wa-split-panel (72 %) ─────────────────────────────────────────┐                │
│  search input         │ section.center                              │ aside.right      │                │
│  wa-tree              │  .toolbar (Fit, Section X/Y/Z, Handles,     │  info panel      │                │
│  Assemblies / Parts   │   Connections, Edges, Ghost, Isolate, hint) │  (assembly: BOM, │                │
│                       │  .stage → WebGL canvas + labels + progress  │   plates; part:  │                │
│                       │           + error overlay                   │   props, FEM,    │                │
│                       │  .parameters (sliders, assemblies only)     │   handles…)      │                │
└───────────────────────┴─────────────────────────────────────────────┴──────────────────┴────────────────┘
```

| Screen / view | Purpose | Files |
|---|---|---|
| **Browse** (default, `#/assembly/<name>` or `#/part/<id>`) | Navigate the project tree, view an assembly or part in 3D, pick nodes, inspect | `src/main.ts:155-217`, `tree.ts`, `viewer.ts`, `info.ts` |
| Browse → assembly info | description, problems callout / "Checks pass.", BOM table (hover highlights instances in 3D, click opens the part), BOM CSV link, **Print plates** (lay out, SVG plates, ZIP) | `info.ts:29-63`, `plates.ts` |
| Browse → part info | size, volume, material, mass, print profile, source file, other fields; "Show on its own"; STL download; **FEM** section; connections table; handles table | `info.ts:65-136`, `fem.ts` |
| Browse → parameters bar | One slider per assembly parameter; changing it reloads the scene (rebuilds on the server) | `main.ts:276-301`, `store.ts:107-113` |
| **Changes** | Pick two git revisions → Compare (server job) → list of changed parts/assemblies → 3D diff in 5 modes (changes/overlay/swipe/before/after), section, views, source diff | `src/main.ts:178,213`, `changes.ts`, `diff.ts`, `diffviewer.ts` |
| **Settings** | Print bed X/Y, max print height, gap between parts (browser-local) | `main.ts:303-344` |
| FEM picture dialog | Enlarged result image with sibling-picture switcher | `fem.ts:155-181` |
| Standalone diff report | The Changes tab alone, data embedded, no picker | `report.html`, `src/report.ts` |

Main flows (inferred from code [I], behavior of the first four confirmed in the running app [V]):

1. **Browse a project**: open → root assembly shown → expand tree → click tree row or 3D solid → info panel updates. Click in 3D selects the deepest node; clicking again, or Alt-click, climbs to the parent; empty space clears (`main.ts:94-104`).
2. **Tweak parameters**: slider → `setValue` → URL hash updated with `replaceState` → scene refetched (latest request wins, `store.ts:107-113`, `319-346`).
3. **Print preparation**: Settings (bed) → select root assembly → *Lay out* → plate SVGs → *Download the STLs (zip)*; per-part *Download STL*; *Download BOM (CSV)*.
4. **Design review**: Changes tab → choose From/To → Compare → pick changed item → inspect modes.
5. **FEM**: select a printed part → verdict (fresh/stale) → *Run the check* (server runs `cadder fem … --viz`, progress polled) → criteria table + pictures → enlarge in dialog.
6. **Edit sources, then reload**: when the watcher sees source changes the header shows "Sources changed" + **Reload** (`main.ts:172-175`). The studio never edits the model; editing happens in the user's editor. [I]

Not in the UI: project creation/opening (the project is fixed by the CLI argument `--project`), any export other than STL/ZIP/CSV, undo, saving.

## Styling and Tokens

**Approach [V]:** plain global CSS (`src/style.css`) written against light-DOM Lit templates, class-name based (no CSS modules, Tailwind or CSS-in-JS), layered on **Web Awesome's default theme** (`main.ts:4-5`; only the `layers.css` + theme, "without native element styles", so native `<button>`, `<select>`, `<input type=range|checkbox>` are unstyled by the kit and styled by hand or left at browser defaults). Web Awesome components imported: button, callout, dialog, input, slider, spinner, split-panel, tree, tree-item (`main.ts:6-14`).

**Design tokens:** Web Awesome ships ~1,900 `--wa-*` declarations (counted in loaded stylesheets) with `--wa-color-brand-fill-loud: #0071ec`, `--wa-font-family-body: ui-sans-serif, system-ui, sans-serif`, `--wa-space-m: 1rem`, `--wa-border-radius-m: .375rem`. **The app's own CSS consumes exactly one**: `font-family: var(--wa-font-family-body, …)` (`style.css:7`). The app defines **no custom properties of its own**. So two unrelated palettes coexist: WA's (blue `#0071ec`, used by `wa-button variant="brand"`, slider, focus rings of WA parts) and the app's hard-coded blue `#2563eb`. [V]

**Values actually in use in `style.css` [V, counted]:**

- **Colors**: 37 distinct hex values + 2 `rgba(255,255,255,.85)`. Most used: text-muted `#5a6170` (14×), border `#d9dde3` (11×), accent `#2563eb` (9×), muted-light `#8a909c` (4×), panel bg `#fafbfc` (3×), hover `#eef3ff` (3×), button border `#c9ced6` (3×). Base text `#1d2330`, page `white`.
- **Semantic colors, near-duplicates**: greens `#15803d`, `#1b8a4b`, `#2a9d8f`, `#1b9a55` (in TS); reds `#b91c1c`, `#c4372c`, `#d1495b`, `#d9483b`; ambers/oranges `#b45309`, `#b36a00`, `#c2410c`, `#e8902a`, `#f2b56b`; blues `#2563eb`, `#1f6feb`, `#2f6fe0`, `#2266ff`. Badge "changed" (`#b36a00`) vs FEM "stale" (`#b45309`) vs "Sources changed" (`#b45309`) are three different ambers for similar meanings.
- **Font family**: body = WA's `ui-sans-serif, system-ui, sans-serif` (computed [V]); mono = `ui-monospace, Menlo, monospace` (2 declarations, `style.css:581,763`). No webfont.
- **Font sizes (px)**: 10, 10.5, 11, 11.5, 12 (12×), 12.5 (7×), 13, 14 (body), 17 → **9 sizes**, many half-pixels.
- **Border radius (px)**: 2, 3, 4, 5, 6, 12 → 6 values; buttons use 5, FEM chips 4, panels 6.
- **Spacing**: no scale. gaps 2/4/6/8/12/16/24 px; paddings 3/4/6/8/10/12/14/24/40 px in many combinations.
- **Borders**: 1 px solid `#d9dde3` everywhere; no shadows used anywhere (`box-shadow` appears once: the selected-row inset bar `style.css:612`).
- **Z-index/overlays**: none declared; Settings uses `position: fixed; top: 44px` (a hard-coded header height, `style.css:427-431`).
- **3D colors (TypeScript)**: part kinds printed `#e8902a`, cut `#c8a878`, sheet `#b8a070`, purchased `#a8acb2`, reference `#d4d4cc`; viewport clear color `0xeef0f3`; selection highlight `0x2266ff` (blue emissive); joint colors Fixed `0x7a7a7a`, Revolute `0x2a9d8f`, Slider `0xd1495b`; diff colors ghost/solid/before/after/added/removed (`src/viewer.ts:20-28`, `diffviewer.ts:38-45`). 32 hex literals across 3 TS files, plus 6 inline `style="background:#…"` swatches in `changes.ts:378-390`. The tree's "printed" dot (`style.css:108-114`, `#e8902a`) and 3D color duplicate each other by hand.

**Dark/light:** light only. `color-scheme: light` is forced (`style.css:5`); no `prefers-color-scheme`, no `.wa-dark` class, no theme switch. [V] The app's hard-coded hexes would not adapt even if the WA dark class were applied.

**Hardcoded values bypassing tokens:** effectively **all of them**: ~100% of colors, sizes, radii and spacing in `style.css` (782 lines; 1 token reference). Examples: `#5a6170` ×14, `font-size: 12.5px` ×7, `border-radius: 5px`, `top: 44px` header offset.

## Component Inventory

There is no shared component layer: UI pieces are **`render*()` functions returning Lit templates**, styled by class names. Usage counts are `grep` counts of the tag/class in `src/*.ts` [V], so approximate for conditionally rendered items.

| Component / pattern | Where | Variants / props | Uses | Notes |
|---|---|---|---|---|
| Tab bar (`header.top nav button`) | `main.ts:161-169`, `style.css:36-48` | `.active` | 3 | Native `<button>`, not ARIA tabs; own styling. |
| Toolbar toggle button (`.toolbar button`) | `main.ts:238-239`, `changes.ts` (modes, sections) | `.on` | ~16 in Browse + ~14 in Changes | Native button, own style; **also reused** for Changes toolbar, so 2 toolbars share a rule. |
| Primary button (`.picker button.primary`) | `changes.ts:240` | `:disabled` | 1 | Third blue-button look (`#2563eb` filled, scoped to `.picker`). |
| Chip button (`.fem-pictures button`) | `fem.ts:171` | `.on` | N | Fourth button style (`#1f6feb`, 4 px radius). |
| `<wa-button>` | `main.ts`, `fem.ts`, `info.ts`, `plates.ts` | `size="s"`, `variant="brand"\|"neutral"`, `loading`, `disabled` | 7 | The only kit button; looks different from every native one (dark neutral fill in Settings, screenshot 04). |
| Text link as button | `info.ts:59,97`, `plates.ts:31` | `<a download>` | 4 | Downloads are plain blue underlined links, visually unlike buttons. |
| `<wa-input>` | `main.ts:180,317-336` | `size`, `type=number`, `label`, `with-clear` | 5 | Search + Settings fields. |
| `<select>` (native) | `changes.ts:225,327` | revision pickers, view picker | 3 | Own style `.picker select`, `.changes .toolbar select`. |
| `<input type=range>` (native) | `changes.ts:339,358` | opacity, section | 2 | **Duplicate of `wa-slider`** (used in Browse for section + parameters, `main.ts:248,287`, 2 uses). |
| `<input type=checkbox>` | `changes.ts:279` | | 1 | Native. |
| `<wa-slider>` | `main.ts` | | 2 | Parameters, Browse section plane. |
| `<wa-tree>` / `<wa-tree-item>` | `tree.ts` | selection=single, `expanded`, `.selected`, `data-*` | 1 tree, many items | Selection and routing encoded in `data-*` attributes (`main.ts:134-146`). |
| `<wa-split-panel>` | `main.ts:178,198` | `position-in-pixels`, `primary` | 2 (nested) | 300 px left default; 72 % right. |
| `<wa-callout>` | `info.ts:39`, `fem.ts:127`, `plates.ts:22,33` | `variant="danger"\|"warning"` | 4 | Meanwhile `renderError` (`main.ts:347-360`) and `.diff-error` use hand-made error boxes: **3 error-presentation patterns** (callout, `.error` overlay, `<details class="diff-error">`, plus `p.fem-error` text). |
| `<wa-dialog>` | `fem.ts:159` | `label`, `open` | 1 | Only modal. |
| `<wa-spinner>` | many | | ~7 | Plus plain text "building…", "Loading…", "meshes 3 / 7". |
| Status badge `.badge` (+`.badge-dot`) | `tree.ts:15-20`, `changes.ts` | `added/removed/changed/unchanged/error` | ~8 | Text-only colored labels. |
| FEM status chip `.fem-status` | `fem.ts` | PASS/MARGINAL/FAIL/none | 2 | **Second status vocabulary**, solid-fill pill, unlike `.badge`. |
| Info table (`table.props/.bom/.handles/.connections/.fem-criteria`) | `info.ts`, `fem.ts` | | 5 tables | Compact 12.5 px tables, all in `.right`. |
| Panel header bars (`.toolbar`, `.parameters`, `.top`, `.picker`, `.diff-summary`) | `style.css` | | 5 | Same `#fafbfc` + `#d9dde3` border, 5 slightly different paddings. |
| List rows (`.diff-items li`) | `changes.ts:293` | `.sel`, `.head` | N | The only list with `tabindex=0` + Enter/Space handling (`changes.ts:293-300`). |
| Print-plate figure (SVG) | `plates.ts` | | per plate | Own colors `#f2b56b`/`#b8651a`. |
| 3D labels (`.handle-label`, `.connection-label`) | `viewer.ts:433`, CSS2DRenderer | | | Overlay HTML in the canvas. |
| Tooltips | `title=` attributes only | | ~15 | **No tooltip component.** Primary way help is given (toolbar buttons, tree rows). |
| Menus, tabs (ARIA), icons | none | | 0 | |

**Third-party UI / icons:** Web Awesome only (and three.js addons: OrbitControls, CSS2DRenderer, ViewHelper). **No icon library**; no icons at all (see Assets).

**Duplicates and inconsistencies [V]:** four blue-button/active-state variants (`.top nav .active` grey, `.toolbar .on` `#2563eb`, `.picker .primary` `#2563eb`, `.fem-pictures .on` `#1f6feb`) + `wa-button` brand blue `#0071ec`; two slider implementations (`wa-slider` vs native range); two status vocabularies (badge text vs FEM chip); two spinner idioms; a section plane implemented twice (`main.ts:123` and `changes.ts:169`, near-identical code); the 3D viewer set-up duplicated in `viewer.ts` and `diffviewer.ts` (renderer, lights, ViewHelper, picking, resize).

## Assets

[V] The app has **no image, icon or font assets** in `studio-app/` (`git ls-files` shows no svg/png/font files there). Index has no favicon (`index.html`). The brand is the text "cadder studio" (`main.ts:159`).

- Icons: none; controls are text labels. The only glyphs are the Unicode `⇔` in the swipe divider (`style.css:670`) and `●` for the printed-part tree marker (`style.css:110`). The tree chevrons come from Web Awesome (inline SVG in the shadow DOM). [V/I]
- Fonts: system stack only (no `@font-face`).
- Raster content: FEM result PNGs and print-plate SVGs are generated by the backend (`/api/fem/{name}/files/…`, `plates.ts`), not assets. [V]
- Outside the studio, `src/cadder/hardware/vslot_*.svg` are CAD sketches, unrelated to the UI.
- Web Awesome's default theme CSS (60 KB) is part of the build output `static/assets/index-*.css`.

## Accessibility and Responsiveness

**Keyboard / focus**
- No custom `:focus`/`:focus-visible` rules in `style.css` [V: grep]. Native buttons/selects keep the browser's default ring [I]; Web Awesome parts bring their own. In my probe a programmatic focus on a toolbar button reported `:focus-visible: false` (expected after mouse interaction), so keyboard focus appearance was **not verified**.
- The 3D viewport is mouse-only: picking is a `pointerup` raycast (`viewer.ts:343-359`), and OrbitControls' keyboard support is off unless `listenToKeyEvents` is called, which it isn't [V]. Selecting a node by keyboard works only through the tree (`wa-tree`; its keyboard behavior was not tested [I]). BOM rows are `<tr @click>` without `tabindex` (`info.ts:46-52`), so they are **not keyboard operable** [V].
- Only one custom list is keyboard-aware (`changes.ts:293-300`). Plate footprints (`plates.ts:55`) are hover-only.
- Alt-click (climb to parent) has no keyboard equivalent. [V]

**ARIA / semantics** [V: grep]: 1 `role="img"` + `aria-label` (plate SVG, `plates.ts:52`); 2 `alt=` (FEM images); nothing else. Tabs are plain buttons with no `role="tab"`/`aria-selected`; toggle buttons express state only through a CSS class `.on`, no `aria-pressed`; the Settings view and dialogs rely on WA's built-in semantics; the 3D canvas has no label/description; header uses `<header>`, panels `<aside>/<section>` (these show up as landmarks in the accessibility tree [V]). The accessibility snapshot listed `wa-button` ("Lay out") as `generic`, not a button role, so how it is exposed to assistive tech should be double-checked. [open]

**Color contrast red flags [I, from hex values, not measured with a tool]:**
`#8a909c` on white (used for `.muted`, `.component`, hint text; used 4×, ≈3.2:1) is below 4.5:1 for 12 px text. `#7a8394` badge "unchanged" and diff `.hunk` text (≈3.9:1), `#fff` on `#6b7280`/`#c2410c` chips borderline. `#5a6170` on `#fafbfc` (≈6:1) passes. Color alone distinguishes joint types and badge kinds in places (Slider red vs Revolute teal; green/red added/removed), and the diff red/green pair is a color-blindness concern. 

**Responsiveness [V]**
- No `@media` queries or container queries (0 in CSS). Layout is two nested `wa-split-panel`s with `--min: 160px` and a 300 px default tree.
- **~1000 px and up** looks right (screenshot 06 at 1440×900). At **800×600** it works, but the part panel truncates tables ("size 20 × 10 ×", 03) because the right panel is 72/28 of the remaining width.
- **375×812** is broken: the three panels are squeezed, toolbar buttons wrap vertically and overlap the info panel (screenshot 07). The header wraps the brand. 
- Implied minimum: roughly **800×600**, desktop with a mouse; touch is not designed for (pointer events, hover for BOM → 3D highlighting, tiny 12–12.5 px controls).
- `html, body` fixed at `100vh`/`100%`, `font-size: 14px` pixel-based (no rem), so browser text-size preferences don't scale it.

## UX Pain Points

Observations only, not decisions.

1. **Settings overlay leaks** [V, screenshot 04]. It's `position: fixed` over the page but the split-panel dividers and the 3D labels ("wall", "bottom") show through it, and its `top: 44px` assumes the header height. Settings as a "tab" is really a modal page that hides the viewer, yet "Done" returns to Browse rather than the previous tab.
2. **Toolbar overloaded and under-explained** [V]. Nine toggles in one wrapping row with a permanently shown gestural hint ("click: select · again or alt-click: parent · empty space: whole assembly"); the hint is the only discoverability for the climb-to-parent gesture. Handles/Connections are on by default and add labels on every selection ("Fixed", "Fixed (check)", "Slider" labels over the model, screenshot 02), which obscures the model.
3. **Right panel is a long mixed scroll** [I/V]. For a part: properties, STL link, FEM section (verdict, button, criteria, pictures, report), connections, handles, in that order; for the root assembly: description, checks, BOM, CSV link, print plates. Key actions (Download STL, Run check, Lay out) are buried or are styled as links/small buttons. Property keys appear raw (`material_axis`, `frame`, `structural`, screenshot 03).
4. **Inconsistent action vocabulary**: downloads are links, other actions are `wa-button`s, view toggles are native buttons; "Show on its own" vs "Isolate" are different actions with similar names.
5. **Navigation model is hidden**: selecting an assembly in the tree both changes the 3D view and (for sub-assemblies) swaps the "shown" top-level assembly (`tree.ts:89-114`); Parts group opens only when the view is a part. The URL doesn't include the tab, so reload/share from Changes or Settings returns to Browse.
6. **Missing/weak states**
   - *Empty*: Changes tab opens with a grey page "Pick two revisions and Compare." and nothing else (05); no empty-state guidance for projects with no parameters, plates or FEM (plain `.muted` sentences).
   - *Loading*: header text "building…" + spinner, "meshes n / m" text; no skeleton for the info panel except a bare spinner in the property table (`info.ts:91`); viewport has no placeholder before meshes arrive.
   - *Error*: build errors appear as an overlay box over the top of the viewport (`style.css:376-391`); API/FEM/plates/diff errors use 3–4 different patterns (see inventory); no retry affordance except Reload.
   - *Disconnected server*: `poll()` swallows errors silently (`store.ts:278-280`): the UI never says the server is gone.
7. **Changes tab differs structurally from Browse**: own toolbar contents, own list, own details strip (bottom, max 34 % height); no shared selection/camera; the picker defaults to "HEAD" vs "working tree"; "Zoom to change", "Hardware", "Flip" have no explanation beyond `title`.
8. **Hover-dependent affordances**: BOM row hover highlights 3D instances (`info.ts:47-48`), plate footprint hover too; unavailable on touch/keyboard.
9. **Dense typography**: body 14 px with most panel text at 12–12.5 px and 11 px captions; the info tables are tight (2 px row padding).
10. **Parameters bar** sits below the viewport and shows only when an assembly has parameters; slider labels are raw parameter names (`style.css:407`), truncated at `10em`.

## Redesign Constraints

1. **No design-system seam to hook into.** Colors/sizes are literals in `style.css` (and ~38 literals in TS for the 3D scene and legends). Introducing tokens means touching every rule; the 3D palette needs a TS-side token source (CSS variables read via `getComputedStyle`, or a shared constants module).
2. **Web Awesome is the structural kit** for tree, split panels, dialog, slider, input, button, callout (`main.ts:6-14`). Restyling is possible through `--wa-*` variables, `::part()` (already used: `.tree wa-tree-item.highlighted::part(label)`, `style.css:115`) and the WA theme, but a non-WA look for tree or split-panel means replacing them. The design decision to import WA's `layers.css` + theme but skip the native-element styles (`main.ts:3`) must be revisited if a real theme is wanted. [V]
3. **Layout is coupled to `wa-split-panel` and fixed numbers**: 300 px tree, 72 % right split, `top: 44px` for Settings, `--min: 160px`; `.main` uses `height: 100vh` flex (`style.css:12-16,61-81`). Panels' content is in `info.ts`'s `render*` functions with table markup, so changing the panel structure means editing both CSS and templates. [V]
4. **Two independent WebGL viewports** (`Viewer`, `DiffViewer`) that each own their renderer, lights, clear color (`0xeef0f3`), ViewHelper (the orientation gizmo drawn in canvas, not stylable by CSS) and canvas-sized picking; the section-plane UI is duplicated. Toolbar overlays (labels, legend, progress, error) are absolutely positioned DOM above the canvas (`.stage`). Anything that resizes the canvas host is observed by `ResizeObserver` and refits only if the camera is untouched (`viewer.ts:365-373`). [V]
5. **Light DOM + global CSS**: class names are global; the same classes (`.toolbar`, `.stage`, `.view`, `.badge`, `.muted`) are shared by Browse and Changes; changes in one affect the other and the standalone report (`report.html` imports `style.css` too). [V]
6. **Single-file report build** (`vite-plugin-singlefile`) inlines everything including Web Awesome parts it imports; any new asset (font, icons) must be inlinable and must stay in the 4 MB chunk budget it configures (`vite.report.config.ts:14`). [V]
7. **Output goes to `src/cadder/studio/static/` (git-ignored), served by FastAPI**, shipped in the wheel (G12); the Python tests run with `static_dir=None`, so a broken build is not caught by CI unless `make studio` runs there. [V/open]
8. **No frontend tests, no linter, no visual regression.** Only `tsc`. A redesign has no safety net; Playwright is not installed (checked: `playwright` Python module and `ms-playwright` cache absent). [V]
9. **State/routing**: view+selection+parameter values are in the URL hash, and `Store` is the only source of truth; a new information architecture (e.g. tab in the URL, different panels) means changing `store.ts` routing and `main.ts` together. [I]
10. **Project rules** that bind the work: cadder must stay generic (CLAUDE.md, C1: no project-specific content in code/tests/docs); decisions in `docs/decisions.md`; G3 prefers reusing libraries over writing UI code; G6 chose Lit + Web Awesome + plain three.js and "No React; Vue only if the panels outgrow hand-written components" (`docs/rfc/studio.md`). A move away from Lit/WA would reopen G6. [V]
11. **Hard-coded domain colors** carry meaning: printed = orange, joint types, diff green/red/blue. Changing them touches 3D, tree dot, plate SVG and legends together.

## Open Questions for me

1. **Scope**: is the redesign limited to the studio (Browse/Changes/Settings) and the standalone diff report, or also the HTML outputs of other commands (`cadder report`, FEM `report.md`/pictures, `cadder photo`)? I audited only `studio-app/`. Other generators (`src/cadder/report.py`, `src/cadder/fem/viz*.py`) were not inspected.
2. **Keep Web Awesome and Lit** (G6), or is replacing them on the table? This is the biggest constraint on how far the visual redesign can go cheaply.
3. **Targets**: desktop-only (≥ 1000 px) acceptable, or must it work on tablet/phone? Today anything below ~800 px breaks.
4. **Dark mode** and **a11y level** (WCAG AA?) required? Currently neither.
5. **Who are the users** (the author and collaborators of cadder projects, or a wider audience)? This changes how much onboarding/empty-state work is warranted.
6. **Should the studio stay read-only** (no model editing)? Edits happen in the editor today; the Settings tab is the only thing it writes (to `localStorage`).
7. **CI**: does CI run `make studio`? I did not verify, and it decides whether a frontend test/lint step can be added.
8. **Real-project views**: the screenshots use the tiny fixture project (`tests/fixture`: 2 assemblies, 9 parts). Large projects (long BOMs, deep trees, many parameters, FEM results with pictures, an actual Changes comparison) were not visually audited; the FEM result view, a populated Changes diff and the plates SVG were not captured (no FEM solver results/second revision to compare in this run).

## Screenshots

Captured with the built-in browser against `cadder studio` on the fixture project (viewport 800×600 unless noted); stored in `docs/audit/screenshots/`. They are JPEGs taken from the pane (Playwright was not available, and nothing was installed).

| File | State |
|---|---|
| `01-browse-assembly-root.jpg` | Browse, root assembly `slide`: tree, 3D, BOM, plates button |
| `02-browse-subassembly-selected.jpg` | Sub-assembly `sled` selected: connection labels over the model |
| `03-browse-part-block.jpg` | Part `block` on its own: info panel truncated, FEM "never checked", handles |
| `04-settings-overlay.jpg` | Settings: dividers and 3D labels leak through the overlay |
| `05-changes-empty.jpg` | Changes tab before any Compare (empty state) |
| `06-browse-1440x900-plates.jpg` | 1440×900 after "Lay out" (scaled by the capture tool to 800×500) |
| `07-browse-375x812-broken.jpg` | 375×812: layout breakdown |

Not captured: a computed Changes diff, an FEM result with pictures, the FEM dialog, error states.
