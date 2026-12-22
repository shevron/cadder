> Repo notes: in this repository the tokens are `studio-app/design/tokens.css` (set `data-theme="light" | "dark" | "system"` on `<html>`), icons are in `studio-app/design/icons/`, and component guidance (`studio-app/design/components.md`) applies to the Lit templates in `studio-app/src/`. The live design system with component previews lives in the claude.ai artifact "cadder studio design system".

# cadder studio

The visual language for the cadder studio web interface: a viewport-first workspace for browsing, comparing and checking parametric CAD models. Read this first. The tokens are in `tokens.json` (compiled to `tokens.css`), the components under `components/`, the icons under `assets/Icons/`.

Status: first version, built from the layout directions agreed in the design review (Browse and Changes, wide and narrow). The mark in `assets/Logos/` is a placeholder; the project has no logo yet.

## Principles

1. **The model comes first.** The 3D viewport fills the window. Everything else floats over it in a few quiet panels that can be collapsed. Chrome never competes with the geometry.
2. **Color means something.** Blue is interaction and selection. Orange is "this part is printed". Teal, magenta and amber are the three states of a change. Nothing else is colored. A color is never the only signal: pair it with a word, a sign or a shape.
3. **Dense, but readable.** This is a working tool. Text is small (12 to 13px) but never below 12px, always 4.5:1 or better, and spaced on a 4px grid.
4. **One way to do each thing.** One button set, one status vocabulary, one error pattern, one slider, one way to show a key and its value. If a screen needs something new, add it here first.
5. **Resizes gracefully.** The same parts rearrange at narrower widths; they do not turn into different parts.

## Content fundamentals

- **Plain words, sentence case.** "Show on its own", "Run check", "Download STLs". No title case, no trailing periods on buttons.
- **Verbs on actions, nouns on views.** Buttons say what they do. Tabs and tools name what you get: Browse, Changes, Section X.
- **Human labels for fields.** "Material axis", not `material_axis`; "Build direction", not `build_dir`. Map keys to labels in one place in the code. Unknown keys fall back to the key with underscores replaced by spaces and the first letter capitalized.
- **Units always shown, with a space.** `20 mm`, `2.5 g`, `2 cm³`. Dimensions use ×: `20 × 10 × 10 mm`.
- **Say what happened.** "Never checked", "Up to date", "Sources changed". Errors state the problem and the next step; they never show a bare exception name.
- **Hints once, where needed.** The viewport hint about parent selection appears in the tooltip and in an empty-state line, not permanently on screen.

## Visual foundations

### Color

All colors are roles in `tokens.json`, defined for a light and a dark theme. Never use a hex value in component CSS.

| Family | Tokens | Used for |
| --- | --- | --- |
| Neutrals | `viewport`, `surface`, `surface-sunken`, `surface-hover`, `line`, `line-control`, `ink`, `ink-muted` | Everything structural |
| Accent | `accent`, `on-accent`, `accent-soft`, `on-accent-soft`, `focus` | Primary action, selection, links, focus ring |
| Dock | `dock`, `on-dock`, `dock-pressed`, `on-dock-pressed` | The viewport tool dock only |
| Status | `success`, `warning`, `danger` plus `-soft` and `on-*-soft` | Messages, FEM verdicts, sync state |
| Domain | `printed`, `printed-soft`, `on-printed-soft` | Printed-part marker and badge |
| Change | `diff-added`, `diff-removed`, `diff-modified`, `diff-before` plus soft pairs, `on-diff` | The Changes view and source diffs |
| Scene | `model-*`, `joint-*` | 3D meshes and joint markers |

Rules:
- The viewport token is the 3D clear color. The 3D code reads tokens (through `getComputedStyle`), so a theme switch recolors the scene.
- Text on a `-soft` fill uses its `on-*-soft` partner. Text on `accent` uses `on-accent`.
- Added, removed and modified always carry a sign (+, −, ~). Removed is also drawn as a dashed outline with no fill, and Before as a dashed gray outline.
- Joint colors are always paired with a label (Fixed, Revolute, Slider).
- Selection in 3D: a 3px (CSS px, times devicePixelRatio) silhouette outline in `model-selection-edge` (themed, 5.6:1 on the light viewport and 7.0:1 on the dark) plus a 15% tint of `model-selection` mixed into the part color. Never an emissive fill, which washes parts out. A 1px edge line is too faint; use a screen-space outline (post-processing outline pass) or, if the single-file report cannot afford the chunk, an inverted-hull shell. Where the outline sits against another part of a similar tone (orange on orange) the tint carries the selection; Isolate and Ghost are the tools for hard cases.
- Diff view modes:
  - Changes: added `diff-added`, modified `diff-modified`, removed as a dashed `diff-removed` outline with no fill, unchanged parts ghosted in `diff-context` at about 25% opacity, and the Before state as a dashed `diff-before` outline.
  - Overlay: two translucent solids: the before state in `diff-removed` and the after state in `diff-added`, at about 45% opacity with depth write off and full-color edge lines, so each state stays identifiable where they overlap. Unchanged parts are `diff-context`, ghosted. It is not a material-level diff like Changes.
  - Swipe, Before and After: every part in the neutral `diff-solid`. The diff data carries no part colors and the view is about geometry, so there is no tint and no "true color" version; if the data ever carries part kinds, use the `model-*` tokens then.
- Scene lights use `scene-light-sky`, `scene-light-ground` and `scene-light-key`, the same in both themes so the `model-*` colors stay true. Intensities stay in code.

### Typography

Interface text is Inter, falling back to the system sans stack. If the app does not ship the font, it renders in the system font and nothing breaks; if it ships it, include it in the single-file report build too. Part codes, commit hashes, paths and diffs use the mono style.

| Style | Size / line | Use |
| --- | --- | --- |
| `title`, `heading` | 16/22, 18/24, 600 | Selected item name, dialog title |
| `body`, `body-strong` | 13/18, 400 and 600 | Default text, rows, buttons |
| `caption` | 12/16 | Labels, hints, table headers |
| `eyebrow` | 11/16, 600, +0.06em, uppercase | Group labels such as PARAMETERS |
| `mono` | 12/16 | Codes, hashes, paths, diffs |

Sizes are in rem so the user's browser text size applies. Numbers that change (slider values, masses) use tabular figures.

### Space, radius, elevation

- Spacing is a 4px scale: `space-1` (4) to `space-6` (32). Floating panels sit `inset` (14px) from the window edge and 14px below the 44px top bar.
- Radius: `radius-sm` (6) for rows and chips, `radius-md` (8) for buttons and inputs, `radius-lg` (12) for panels and the dock, `radius-pill` for the breadcrumb and status pills.
- Elevation: panels over the viewport use `shadow-card` and a 1px `line` border. Popovers and dialogs use `shadow-pop`. The dock uses `shadow-dock`. Nothing else casts a shadow.
- Layers: see the `z-*` tokens.

### Borders and controls

Dividers use `line`. Anything the user must find (an input, a secondary button, a select) uses `line-control`, which meets 3:1. Focus is a 2px ring in `focus` with a 2px offset, on every interactive element, never removed.

## Layout

The shell is the same at every size; the parts rearrange.

| Width | Layout |
| --- | --- |
| 1280px and up | Top bar. Viewport fills the window. Tree panel floats left (`tree-w`), inspector floats right (`inspector-w`). Dock bottom center with text labels. Parameter slider bottom left. |
| About 900 to 1279px | One right column (`inspector-w`): tree on top, inspector below, a draggable divider between them. The column can be hidden. The viewport content centers in the remaining space. Dock keeps text labels. |
| 800px and below | Same column at `column-w-compact`. The dock switches to icons with tooltips. |
| 700px and below | The column is an overlay, closed by default, opened by a floating button. The dock keeps four tools and a More menu. A bottom-sheet design is future work. |

The top bar holds: logo mark, product name, project name, the Browse / Changes segmented control, the sync status, and a cog that opens Settings in a popover. There is no search in the top bar; the filter lives in the tree panel and filters only the tree.

The shell is built (Browse, Changes, Settings popover). Rules it follows:
- Breakpoints are the `bp-*` size tokens: 1280px, 800px, 700px. A CSS media query must repeat the literal.
- The dock shows labels when it fits in the free area and icons otherwise; it is decided by measuring, not by a breakpoint (see ViewportDock).
- Framing: the camera frames the model in the free area between the panels or beside the column, not under them.
- Tab order: top bar, tree, the column divider (only below 1280px, where the column exists), details, then the dock (a single tab stop; arrow keys move inside it).
- Viewport overlays: the axis helper (`axis-size`) is in the top left corner of the free area, below any top overlay band (mode bar and legend), `inset` from the edges, and hidden at 700px and below. It never sits under a panel, the dock or the ParameterPanel.
- Overlay mode: draw the before state's edge lines in `diff-removed` and the after state's in `diff-added`, not gray, so the two states stay readable where the translucent solids overlap.
- A narrow column never clips: buttons wrap, tables and facts stack (see Button, Table, InspectorFacts).
- The viewport hint is not permanent. An empty-state chip at the top center says "Click a part to select it; click again for its parent" while nothing is selected; alt-click and empty-space selection live in the Isolate tooltip.

The same panel structure serves Changes: the left or top block holds the revision pickers (folded to a summary once compared) and the list of changes, the lower or right block holds the selected change. The diff view modes are a floating ViewModeBar at the top center with the legend below it; the dock carries only tools.

## Web Awesome 3.15 notes

- Primary `wa-button` is `variant="brand"` with `appearance="accent"`; `filled` is the soft fill.
- `wa-tooltip` needs `--wa-z-index-tooltip` set to `--z-popover`.
- The `wa-input` label part is `form-control-label` (the older `label` part is deprecated).
- `wa-popover` does not return focus on close; do it in code.
- `wa-callout` is not used (see Message).

## Interaction states

| State | Treatment |
| --- | --- |
| Hover | `surface-hover` fill (on the dock: lighten with a 10% `on-dock` overlay) |
| Pressed / on (toggle) | In a panel: `accent-soft` fill with `on-accent-soft` text. In the dock: `dock-pressed` fill with `on-dock-pressed`. Always `aria-pressed`. |
| Selected (tree row, list item) | `accent-soft` fill, `on-accent-soft` text, weight 600 |
| Focus | 2px `focus` ring, 2px offset; on the dock `dock-focus`; inside a scrolling list (tree rows) drawn inset |
| Disabled | 45% opacity, no hover, `aria-disabled` or `disabled` |
| Loading | Inline spinner in the button, label kept, width fixed |

## Accessibility rules

- Text is 4.5:1 or better on its ground in both themes; control borders, focus rings and icons 3:1.
- Every control is a real button, input or link with a visible focus ring. Icon-only buttons have an `aria-label` and a tooltip.
- State is exposed to assistive technology: `aria-pressed` on toggles, `aria-current` on the active view, `aria-selected` on tabs and tree items, `role="toolbar"` on the dock.
- Nothing depends on hover. Anything revealed on hover (BOM row to 3D highlight) has a keyboard and touch equivalent.
- Touch targets are at least 44px on touch devices.

## Iconography

Outline icons on a 24px grid, 1.8px stroke, round caps and joins, drawn to be shown at 18 to 20px. The set under `assets/Icons/` covers the viewport tools, the shell and the four message icons (`circle-check`, `circle-info`, `triangle-alert`, `circle-alert`). Warning and danger differ in shape as well as color. Files carry a fixed dark stroke so they preview here; when inlining in the app, replace the stroke color with `currentColor` so icons follow the text color. The semantic rules: an icon never replaces a label unless the width forces it, and then it gets a tooltip and an `aria-label`.

## Components

Live previews are under `components/`. Each README says what the consumer has to provide.

| Group | Components |
| --- | --- |
| Actions | Button, Toggle, SegmentedControl |
| Forms | TextField, Select, Checkbox |
| Status | StatusBadge, Message, FemResult |
| Data | Table |
| Viewport | DockMenu, ViewportDock, ViewModeBar, ParameterPanel, FloatingPanel, TreeRow, InspectorFacts |
| Shell | SyncStatus, SettingsPopover |

Rules that apply across them: a field label is always visible (the tree filter is the one exception); units are a suffix inside the field or in a table header, never in the label; one sentence with an icon is a Message, never a bare red text; a native element is used where it is the better control (Select), and Web Awesome elsewhere (`wa-button`, `wa-input`, `wa-checkbox`, `wa-slider`, `wa-dialog`).

## For other agents

1. Use token names, never raw values: `var(--surface)`, `var(--radius-lg)`, `var(--space-3)`.
2. Reuse a component before making a new one. If a screen needs a variant that is not here, add it here and then use it.
3. Do not introduce new colors, font sizes or radii. If you think you need one, say so.
4. Keep the 3D scene colors in the `model-*`, `joint-*` and `diff-*` tokens.
5. Keep the structure: top bar, viewport, floating panels, dock. Do not add permanent bars that take space from the viewport.
