# Component guidelines

Specs for the shared UI primitives. Token names refer to studio-app/design/tokens.css.

---

# Button

Buttons trigger actions and come in three weights: primary, secondary and ghost, at two sizes.

**Use**
- One primary button per panel at most (Run check, Lay out print plates, Compare). Everything else is secondary or ghost.
- Secondary for supporting actions in a row (Show on its own, Download STL, Download CSV). Ghost for quiet actions and icon buttons.
- Labels are verbs in sentence case. Downloads are buttons, not underlined links.

**Specs**
- Height `control-h` (32px), small `control-h-sm` (28px). Horizontal padding `space-4` (`space-3` when small). Radius `radius-md`. Text `body-strong` for primary, `body` at weight 500 for the rest.
- Primary: `accent` fill, `on-accent` text. Secondary: `surface` fill, 1px `line-control` border, `ink` text. Ghost: transparent, `surface-hover` on hover.
- Disabled: 45% opacity, no hover. Loading: spinner replaces nothing; keep the label and the width.
- Every state shows the `focus` ring on keyboard focus.

**Implementation note.** In the Lit and Web Awesome 3.15 app the three weights are:

| Weight | `wa-button` |
| --- | --- |
| Primary | `variant="brand"` with `appearance="accent"` (`appearance="filled"` is the soft fill in WA 3.15; do not use it) |
| Secondary | `variant="neutral"` with `appearance="outlined"` |
| Ghost | `variant="neutral"` with `appearance="plain"` |

The default `wa-button` look is a loud neutral fill and is not used. Map the `--wa-*` variables onto the tokens in `wa-theme.css` so the border of a secondary button is `line-control`, not `ink`. Native buttons in the toolbar and the dock follow the Toggle and dock specs, not this one.

**In a narrow column** a button never clips. It may shrink (`min-width: 0`, `max-width: 100%`) and its label wraps to two lines. In the inspector action bar, buttons stack full width below 240px.

**The consumer provides** the click handler, the label, and `aria-label` when the button holds only an icon.

---

# Toggle

A toggle button turns one independent option on or off: Handles, Connections, Edges, Ghost, Isolate. It is not a segmented control (those are for exclusive choices) and not a checkbox (those are for filters in a form).

**Use**
- In the toolbar above the viewport, until the dock exists. In the target layout these become dock buttons (see ViewportDock), which have their own pressed style.
- Label is the noun or verb of the option. State is shown by fill and border and by `aria-pressed`, never by color alone.
- Group the toolbar as: view actions (Fit, Section X, Y, Z) as small secondary buttons, then a gap of `space-4`, then the toggles. Gap inside a group is `space-2`.

**Specs**
- Height `control-h-sm` (28px). This is right for toolbar toggles; keep 32px (`control-h`) for toggles inside a form. Padding `space-3`, radius `radius-md`, text `body`.
- Off: same as a small secondary button: `surface` fill, 1px `line-control` border, `ink` text.
- On: `accent-soft` fill, `on-accent-soft` text, 1px `accent` border, weight 600. Hover (off): `surface-hover`. Focus: the 2px `focus` ring.
- The viewport hint ("click: select · again: parent · empty space: whole assembly") sits below the toolbar as `caption` in `ink-muted`, right aligned, on one line with an ellipsis. It may wrap to its own row until the dock exists. In the target layout it moves into a tooltip and the empty state.

**The consumer provides** the label, the pressed state and `aria-pressed`.

---

# SegmentedControl

A segmented control switches between two to four peer views or options, such as Browse / Changes in the top bar or Light / Dark / System in Settings.

**Use**
- For switching the whole view or a mutually exclusive setting. Not for toggling independent options (use a toggle button) and not for more than four choices.
- The top bar uses it for Browse and Changes. In the target layout Settings is not a segment; it is the cog button that opens a popover.
- **Until the shell rework lands, keep Settings as a third segment.** The shell task replaces it with the cog and removes the Settings view. Do not build the popover before then.

**Specs**
- Track: `surface-sunken`, radius `radius-md`, padding `seg-track-pad`, gap `space-half`. Segment: radius `radius-sm`, padding `seg-pad-y` by `space-4`, text `body`.
- Active segment: `surface` fill, `ink` text at weight 600, `shadow-segment`. Inactive: transparent, `ink-muted` text.
- In the top bar mark the active one with `aria-current="page"`. In a settings group use `role="radiogroup"` with `role="radio"` and `aria-checked`.

**The consumer provides** the options and the selection state.

---

# TextField

A text field is a single-line input: the print bed size, the gap between parts, the tree filter. Use `wa-input`.

**Use**
- A visible label above every field: `caption` at weight 600 in `ink`. A hint below it is `caption` in `ink-muted`. The label never carries the unit; the unit is a suffix inside the field ("mm" in `ink-muted`). So "x (mm)" becomes the label "x" with the suffix "mm".
- Numeric fields are `field-w-num` (96px) wide; text fields fill the width of their panel. Numbers use tabular figures.
- The tree filter is the one exception to the visible label: it has a search icon (`search.svg`) as prefix, the placeholder "Filter parts", a clear button (`close.svg`) as suffix once there is text, and a visually hidden label ("Filter parts").
- Validation: an invalid field gets a `danger` border and a Message (danger) below it that says what to change. Do not show validation while the user is still typing.

**Specs**
- Height `control-h` (32px), radius `radius-md`, `surface` fill, 1px `line-control` border, text `body` in `ink`, padding `space-3`. Placeholder in `ink-muted` (4.5:1).
- Hover: border `ink-muted`. Focus: the 2px `focus` ring in place of the border color change. Disabled: 45% opacity, `surface-sunken` fill.
- Gap between label and field `space-1`; gap between fields `space-3`; between groups `space-5`. A "Use the project's default" button is a ghost small button on the same row as the group title, not a full-size button under the field.

**The consumer provides** the label, the value, the unit and the validation message.

---

# Select

A select picks one value from a list of more than four: revision pickers in Changes, the "View..." menu. For two to four exclusive choices use a SegmentedControl.

**Use**
- Use a native `<select>` styled to match the inputs. It gives the platform picker on touch, full keyboard support and a correct accessible name for free, and it handles long revision titles in the list.
- Every select has a visible label above it (`caption`, weight 600) or, in a toolbar, an `aria-label`. A placeholder option is a prompt ("View..."), disabled and selected.
- Long option text ("HEAD: 1144271 Merge pull request #19 from ...") is truncated in the closed control with an ellipsis; the full text is the `title` and is shown in the open list.

**Specs**
- Height `control-h` (`control-h-sm` in the toolbar), radius `radius-md`, `surface` fill, 1px `line-control` border, text `body` in `ink`, padding `space-3` left and `space-6` right.
- Remove the native arrow (`appearance: none`) and draw `chevron-down.svg` at `icon-sm` in `ink-muted` on the right, not clickable on its own.
- Hover: `surface-hover` fill. Focus: the 2px `focus` ring. Disabled: 45% opacity.
- Full width in a panel; auto width in a toolbar.

**The consumer provides** the options, the value and the label.

---

# Checkbox

A checkbox turns a filter or option on or off inside a form or a list header: "Show unchanged". Use `wa-checkbox`.

**Use**
- For filters and options that apply when the user changes them or presses a button. Do not use for a view mode (SegmentedControl) or a viewport option (Toggle).
- The label is to the right, in `body`, and is part of the click target. The whole row is at least 28px high (44px on touch).
- A switch is not used in the studio today. If a future setting applies immediately and has no apply button, add a Switch here first.

**Specs**
- Box: `icon-sm` (16px) square, radius `radius-xs`, `surface` fill, 1px `line-control` border. Checked: `accent` fill, `on-accent` check mark, no border change. Indeterminate: `accent` fill with a dash.
- Gap between box and label `space-2`. Hover: border `ink-muted`. Focus: the 2px `focus` ring on the box. Disabled: 45% opacity.

**The consumer provides** the label and the checked state.

---

# StatusBadge

Status badges are the single vocabulary for short states: kind of node, FEM verdict, sync state and change type.

**Use**
- Replace every ad-hoc badge, chip and colored word. A state is always words plus color; change types also carry a sign.
- Kinds: Assembly (`accent-soft`), Printed part (`printed-soft`). FEM verdicts: Never checked (`surface-sunken`), PASS (`success-soft`), MARGINAL and Stale (`warning-soft`), FAIL (`danger-soft`). Sync: a dot (`success`, `warning`) plus text.
- Change types: a square sign badge (`sign-badge`, 18px), + on `diff-added`, − on `diff-removed`, ~ on `diff-modified`, glyph in `on-diff`; the label beside it is plain text. Removed meshes are drawn dashed, not filled.

**Specs**
- Pill: `radius-pill`, padding `badge-pad-y` by `badge-pad-x`, text `caption` at weight 600. Text color is always the `on-*-soft` partner of its fill.
- Sign badge: `sign-badge` (18px, the body line height) square, `radius-sm`, glyph 12px at weight 700 in `on-diff`. The same size in the tree, the Changes list, the summary and the details table; the label beside it is plain `body`.
- Sentences with an icon are not badges: see Message.

**The consumer provides** the state name and the label text.

---

# Message

A message is one sentence, with an icon, that tells the user the state of something: a check passed, a result is stale, a request failed, or a neutral note. It is the single pattern for errors, warnings, success and info. Do not use `wa-callout`; it does not give this layout.

**Use**
- Put it where the state applies: at the top of the inspector for a check result, under a field for a validation error, above a list for a load failure.
- One sentence, sentence case. For an error say what went wrong and the next step: "The check could not run. Reload and try again." Never show a bare exception name.
- Variants: `success` ("Checks pass."), `info` (neutral note), `warning` (stale result, sources changed), `danger` (failed). Danger and warning are never the only signal: the icon shape differs (circle versus triangle) and the words say it.
- A message may end with one ghost small button (Reload, Retry).

**Specs**
- Layout: icon, then text, in a row. `gap: space-2`, padding `space-3`, radius `radius-md`, no border, text `body`, icon top-aligned with the first line.
- Fill and text per variant: `success-soft` and `on-success-soft`; `accent-soft` and `on-accent-soft`; `warning-soft` and `on-warning-soft`; `danger-soft` and `on-danger-soft`.
- Icon: `icon-sm` (16px) from `assets/Icons/`, stroke `currentColor`, colored with the variant token (`success`, `accent`, `warning`, `danger`). These hold 3:1 or better on their soft fill in both themes.

| Variant | Icon file | Icon color |
| --- | --- | --- |
| success | `circle-check.svg` | `success` |
| info | `circle-info.svg` | `accent` |
| warning | `triangle-alert.svg` | `warning` |
| danger | `circle-alert.svg` | `danger` |

- Roles: `role="status"` for success and info, `role="alert"` for danger and for a warning that blocks an action. The icon is `aria-hidden="true"`; the sentence carries the meaning.

**The consumer provides** the variant, the sentence, and an optional action.

---

# FemResult

The strength-check section of the inspector. It has four states: no check, running, a result, and a stale result.

**States**
- Never checked: the pill "Never checked" and one primary button, "Run the check".
- Running: a Message (info) "Checking..." with an inline spinner in place of the icon; the button is disabled and keeps its width.
- Result: a pill with the verdict (PASS, MARGINAL, FAIL), one Message sentence that says what limits the design ("Passes. The tightest margin is stress at the fixed face."), the criteria list, then the pictures, then a secondary "Run again" button.
- Stale: the old result stays visible under a Message (warning) "Sources changed since this check." with a ghost small "Run again" button.

**Criteria list**
- Use the Table spec when the column is 320px or wider, with the columns Criterion, Value, Limit and Verdict (a StatusBadge pill). Numbers are right aligned with units in the header.
- In a narrower column each criterion is a block: the name on the left and the verdict pill on the right, then a `caption` line "value of limit unit" in `ink-muted`. Rows separated by a 1px `line`. Never put four columns in 200px.
- Order: failing criteria first, then marginal, then passing.

**Pictures**
- A grid of thumbnails, two columns, `space-2` gap. Each thumbnail is a `<button>` with an `<img>` (with `alt` naming the result, for example "Von Mises stress"), radius `radius-md`, 1px `line` border, and a `caption` under it. Hover: `line-control` border. Focus: the 2px `focus` ring.
- Pressing a thumbnail opens the picture dialog.

**Picture dialog**
- A `wa-dialog` (modal) with `surface` fill, `radius-lg`, `shadow-pop`, over a `scrim` backdrop, at `z-dialog`. Title in `heading` (the picture name) with a ghost icon button using `close.svg` and `aria-label="Close"`.
- The picture is shown contained (`object-fit: contain`), at most 90vw by 80vh, on a `surface-sunken` ground. Below it, a `caption` with what it shows and its scale or legend.
- Several pictures: ghost icon buttons for previous and next (`chevron-down.svg` rotated), left and right arrow keys, and a "2 of 4" `caption`.
- Esc and the backdrop close it; focus moves into the dialog on open and returns to the thumbnail on close.

**The consumer provides** the check data, the pictures with their alt text, and the run handler.

---

# Table

Tables show lists of records with the same fields: the bill of materials, handles, connections, FEM criteria. For a name and its facts use InspectorFacts, not a table.

**Use**
- A real `<table>` with `<th scope="col">` headers. No zebra stripes. At most five columns; in a 320px column use three or fewer.
- Text columns align left, number columns right with tabular figures, codes and paths in `mono`. Units are in the header ("Size (mm)"), not repeated in every cell.
- Text wraps; it never clips (`overflow-wrap: anywhere` for codes). If a table can still be wider than its panel, wrap it in a scroll container with `tabindex="0"` and a focus ring.
- A row that does something (a BOM row highlights the part in 3D) is a focusable row: `tabindex="0"`, `aria-selected` when active, Enter and Space activate it. Hover and focus show `surface-hover`. A row that does nothing has no hover.
- Narrow: below 240px of content width each row becomes a stacked block. The first column is the title in `body-strong`, the other cells follow as label (`caption`, `ink-muted`) above value, using a `data-label` on each cell.

**Specs**
- Header: `caption` at weight 600 in `ink-muted`, 1px `line` below. Cell: `body`, padding `space-1` by `space-2`, 1px `line` between rows. Quantity and index columns 32px wide.
- Total or summary row: `body-strong`, a 1px `line-control` rule above it.

**The consumer provides** the columns, the rows and the active row.

---

# ViewportDock

The dock is the horizontal tool strip floating at the bottom center of the viewport; it holds the view tools (Fit, Isolate, Ghost, Section X/Y/Z, Handles, Connections, Edges) and, in Changes, the diff view modes.

**Use**
- One dock per viewport, centered under the model (centered in the space not covered by the side column on narrow screens). It stays horizontal at every width.
- Order and groups never change: view tools, then section planes, then overlays. A small gap separates groups.
- When the labels no longer fit (about 800px and below), switch to the icon-only variant. Icon buttons need an `aria-label` and a tooltip with the name. Section buttons show the plane icon plus the axis letter.
- The parameter slider is a separate pill above the dock (or bottom left on wide screens), not part of it.

**Specs**
- Container: `dock` fill, `radius-lg`, `space-1` padding, `shadow-dock`; in dark theme add a 1px `line` border.
- Buttons: `radius-md`, text `body` at weight 500 in `on-dock`; icon buttons `icon-btn` square. Pressed: `dock-pressed` fill, `on-dock-pressed` content, `aria-pressed="true"`.
- `role="toolbar"` with an `aria-label`. Arrow keys move between buttons.

**The consumer provides** the tool list, pressed state and handlers.

---

# FloatingPanel

A floating panel is the card that holds the tree, the inspector or the Compare form over the viewport; it can be collapsed so the model gets the whole window.

**Use**
- Panels float `inset` (14px) from the window edge and start 14px below the top bar. Left: tree (`tree-w`) or Compare. Right: inspector (`inspector-w`).
- Every panel has a header with a title and a collapse button. A collapsed panel leaves a small tab at the edge to reopen it.
- Below about 1280px the tree and inspector share one column of the same card style, split vertically by a draggable divider (a 14px strip with a 36 by 4px grip). The column as a whole collapses.
- The filter input belongs to the tree panel and filters only the tree.

**Specs**
- `surface` fill, 1px `line` border, `radius-lg`, `shadow-card`, `z-panel`. Header padding 10 by 12px; body scrolls, header and action bar do not.
- Pinned action bar at the bottom: `line` top border, `space-3` padding, buttons from Button.

**The consumer provides** the title, the content and the collapsed state.

---

# TreeRow

A tree row is one assembly or part in the project tree, with an expand chevron for assemblies and a dot for printed parts.

**Use**
- Indent 20px per level (starting at `space-2`). Assemblies are bold at the first level and carry a chevron; parts do not.
- Printed parts show the `printed` dot before the name. The tree footer or the tooltip explains the dot, since color alone is not enough: the Parts list also names the kind in the inspector.
- Selecting a row selects the node in 3D and fills the inspector at once. Keyboard: arrow keys move, Right and Left expand and collapse, Enter selects.
- Matching text from the tree filter is highlighted in `accent-soft`; non-matching rows hide, ancestors of a match stay.

**Specs**
- Height about 28px (5px vertical padding plus `body` line), radius `radius-sm`, gap 6px.
- Hover: `surface-hover`. Selected: `accent-soft` fill, `on-accent-soft` text, weight 600, `aria-selected="true"`.

**The consumer provides** the node data, the expanded set and the selection.

---

# InspectorFacts

The inspector body shows the selected node as a name, its key facts, then sections for checks and handles, and a pinned action bar.

**Use**
- Header: name (`title`) and a caption line with the kind and parent. Facts follow immediately: label above value, two columns, with human labels and units (see Content fundamentals).
- Sections follow in a fixed order: facts, Strength check (verdict pill and a Run check button), Handles (chips), Connections. Rare or long content (the parts list, print plates) sits in its own section further down and scrolls.
- The action bar is pinned at the bottom: at most two secondary buttons, or one primary and one secondary.
- Selecting something else replaces the content in place; the panel never needs a tab switch.

**Specs**
- Fact label: `caption` in `ink-muted`; value: `body` at weight 500. Grid of two columns, gap 8px by 12px. Numbers use tabular figures.
- Section divider: 1px `line`; section padding `space-3` by `space-4` (`space-3` by 14px in the narrow column). Section title: `body-strong`.
- Handle chip: 1px `line` border, `radius-sm`, `caption`.
- Narrow containers: below 240px of content width a fact stacks its label above its value (use a container query on the panel, not a viewport query). Values wrap (`overflow-wrap: anywhere`); they never clip. Tables in the inspector follow the Table spec and stack the same way.

**The consumer provides** the node's data and a label map for field keys.
