# Component guidelines

Specs for the shared UI primitives. Token names refer to studio-app/design/tokens.css.

---

# Button

Buttons trigger actions and come in three weights: primary, secondary and ghost, at two sizes.

**Use**
- One primary button per panel at most (Run check, Lay out print plates, Compare). Everything else is secondary or ghost.
- Secondary for supporting actions in a row (Show on its own, Download, Download STLs). Ghost for quiet actions and icon buttons.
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

---

# DownloadMenu

The Download button of the Details panel: a small secondary button with a caret that opens a menu of file formats.

**Use**
- One per panel, for the files of what is selected. A file that belongs to one section (the print plates' zip) keeps its own Download button there.
- The server lists the formats of each part and assembly (`cadder.formats`); the page has no list of its own. It adds one item, last: PNG, a picture of the 3D view.

**Specs**
- `wa-dropdown`, `top-start` (the button is at the panel's bottom): `surface` fill, 1px `line`, `radius-lg`, `shadow-pop`.
- Item: the format's name, and under it what the file holds in `caption`, `ink-muted` ("Mesh, as printed").
- Choosing one closes the menu; the button shows its loading state until the file is there. A failure is an error Message over the viewport, until the next download or selection.
- Arrows move, Enter chooses, Esc closes and returns focus to the button (`wa-dropdown` does all three).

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

**Radiogroup variant** (Appearance in Settings, the view modes in Changes): `role="radiogroup"` on the track with an `aria-label`, `role="radio"` and `aria-checked` on each segment, styled like the active segment above. One tab stop (roving `tabindex`); Left and Right move and select; Home and End jump. The top-bar view switch is the other variant: real buttons with `aria-current="page"`.

**The consumer provides** the options and the selection state.

---

# ViewModeBar

The view modes of the Changes view (Changes, Overlay, Swipe, Before, After) as one floating segmented control at the top center of the viewport. It replaces the modes inside the dock, which made the dock too wide.

**Use**
- Always text labels; five short words fit even beside the 280px column. No icons needed.
- It sits at the top center of the free area, `inset` below the top bar's panel start line, with the legend chips in a row directly below it.
- The mode names are a single choice, so it is the radiogroup variant of SegmentedControl: `role="radiogroup"`, `aria-label="View mode"`, roving tabindex, arrow keys move and select.

**Specs**
- A floating bar: `surface` fill, 1px `line` border, `radius-lg`, `shadow-card`, `z-panel`. Inside, a SegmentedControl track (`surface-sunken`) with its normal segments. Padding `space-1` around the track.
- Legend chips below it: `surface` fill, 1px `line`, `radius-pill`, `caption`, a `swatch` square in the diff token, `space-2` gap, wrapping to a second row if needed, `z-labels`. The legend text is always present; the swatch color is never the only signal.
- At `bp-phone` and below the legend sits under the bar and wraps; the bar never wraps.
- **Keep the legend short.** Labels are one or two words: added, removed, modified, unchanged; in Overlay "before" and "after". Longer meaning goes in a tooltip ("removed, or the old position of a part that moved"). The version goes in the chip as plain text with no nested parentheses: "before · HEAD 7c39967", "after · working tree", not "before (HEAD (7c39967a))".
- Where the bar and the legend fit side by side in the free area they do so (bar first, then the legend); otherwise the legend wraps under the bar. The camera framing treats the top overlay band (bar plus legend) as covered, so the model is framed below it and not under it.

**The consumer provides** the modes, the selected mode and the legend entries for that mode.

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

The dock is the horizontal tool strip floating at the bottom center of the viewport. It holds tools only: the diff view modes are not in it (see ViewModeBar).

**Contents**
- Browse: Fit | Section X, Y, Z | Handles, Connections, Edges, Ghost, Isolate.
- Changes: Fit, Zoom to change | Look from | opacity slider | Hardware | Section X, Y, Z.
- Groups never reorder; a thin divider separates them. Order inside a group is fixed.

**Use**
- One dock per viewport, centered in the free area (the window minus the floating panels or the column). It stays horizontal at every width.
- **Labels or icons is decided by measurement, not by a fixed breakpoint.** Show icon plus label when the labelled dock fits in the free area with `inset` on both sides; otherwise icon-only. Measure with a `ResizeObserver` and add a little hysteresis so it does not flicker. Do not collapse part of the dock; it is all labelled or all icons.
- Icon-only buttons need an `aria-label` and a `wa-tooltip` with the name. A section button shows the plane icon plus the axis letter in both variants.
- At `bp-phone` (700px) and below the dock shows, in Browse, Fit, Handles, Connections, Isolate and a More button (`more.svg`); in Changes, Fit, Zoom to change and More. Everything else, including the opacity slider, is in the DockMenu. The menu has its own spec.
- The free area for centering is the window minus the panels and the column; it is measured, not assumed. Hysteresis is `dock-hysteresis`.
- The dock is one tab stop: arrow keys move between its buttons (roving `tabindex`), Home and End jump, Enter and Space activate.

**Section pill.** While a section plane is on, a small pill floats directly above the dock (in the narrow layouts the stack from the bottom is dock, section pill, ParameterPanel, each `space-2` above the last, measured, never overlapping): the axis label, a slider (`slider-w-pill`), and a ghost Flip button (`flip.svg`). It closes when the plane is turned off.

**Look from.** In the dock it is a select with the dock look: transparent fill, `on-dock` text, 1px border in `on-dock` at 35% opacity, `look-from.svg` before the label, `chevron-down.svg` after. In the icon-only variant it is a `icon-btn` square showing only `look-from.svg`, with the native select laid over it at zero opacity, so the platform picker still opens.

**Specs**
- Container: `dock` fill, `radius-lg`, `space-1` padding, `shadow-dock`; in dark theme add a 1px `line` border. Group gap `space-half`.
- Buttons: `radius-md`, `control-h` high, text `body` at weight 500 in `on-dock`, icon `icon-md`; icon-only buttons `icon-btn` square. Hover: 10% `on-dock` overlay. Pressed: `dock-pressed` fill, `on-dock-pressed` content, `aria-pressed="true"`.
- Focus ring: 2px `dock-focus` with a 2px offset (the normal `focus` color is only 2.4:1 on the light-theme dock).
- `role="toolbar"`, `aria-label="Viewport tools"`.

**The consumer provides** the tool list, pressed state and handlers.

---

# DockMenu

The More menu of the dock at phone width (700px and below): a small card that opens above the dock with the tools that no longer fit.

**Contents**
- Browse: Section X, Y, Z, Edges, Ghost (the dock keeps Fit, Handles, Connections, Isolate and the More button).
- Changes: the dock keeps Fit, Zoom to change and the More button. The menu holds Look from, Hardware, an Opacity row and Section X, Y, Z. This is the only place the opacity slider has at phone width.
- Items keep the pressed state they have in the dock.

**Specs**
- A card above the dock, aligned to the More button's side, `popover-gap` above the dock: `surface` fill, 1px `line`, `radius-lg`, `shadow-pop`, `z-popover`, width at least `menu-min-w`, padding `space-1`.
- Item: `control-h` high, `radius-md`, icon `icon-md` and a label in `body`, `space-2` gap. Hover `surface-hover`. Pressed: `accent-soft` fill, `on-accent-soft` text, `aria-pressed="true"` (a toggle) or a check mark after the label for a choice.
- Look from is a row with the label and the native select. Opacity is a row with the label above a full-width slider (`wa-slider`).
- `role="menu"` with `menuitemcheckbox` or `menuitem`; the More button has `aria-haspopup="menu"` and `aria-expanded`. Arrows move, Home and End jump, Esc closes and returns focus to the More button, a click outside closes it. From the More button, Arrow Down goes to the first item and Arrow Up to the last, opening the menu if it is closed. Choosing a toggle keeps the menu open; choosing a one-shot item closes it.

**The consumer provides** the items for the current view and their pressed state.

---

# ParameterPanel

The small floating card with the sliders of a parametric model ("Position 20 mm").

**Use**
- Bottom left of the viewport, `inset` from the edges. On wide screens it is the bottom card of the left column, under the tree card, at the tree card's width; the dock centers in the free area between the columns. In the narrow layouts it sits directly above the dock (and above the section pill when that is open), left aligned to the free area, and is never placed over either.
- One row per parameter: name left, value right (tabular figures, with unit), the slider below. At most three rows before the card scrolls.
- If the free area is narrower than `param-full-w` the card takes the full free width.
- It may cover part of the model; it is a panel, and it can be hidden with its own collapse button when it is in the way (the state persists).

**Specs**
- A FloatingPanel without a header: `surface` fill, 1px `line`, `radius-lg`, `shadow-card`, padding `space-3`, width `tree-w`. Name `caption` in `ink-muted`, value `body` weight 500. The slider is `wa-slider` with the accent fill.
- Each slider has an accessible name (the parameter name) and announces its value with unit.

**The consumer provides** the parameters, their ranges and units.

---

# FloatingPanel

A floating panel is the card that holds the tree, the inspector or the Compare form over the viewport; it can be collapsed so the model gets the whole window.

**Use**
- Panels float `inset` (14px) from the window edge and start 14px below the top bar. Left: tree (`tree-w`) or Compare. Right: inspector (`inspector-w`).
- Every panel has a header with a title and a collapse button. A collapsed panel leaves a small tab at the edge to reopen it.
- Below about 1280px the tree and inspector share one column of the same card style, split vertically by a draggable divider (a 14px strip with a 36 by 4px grip). The column as a whole collapses.
- The filter input belongs to the tree panel and filters only the tree.
- **Wide layout heights.** The floating cards are as tall as their content, up to the window minus the top bar and the insets, so a tree with five rows is a short card, not a full-height empty one. The tree card is top aligned. The details card grows with its content up to the same maximum, with its action bar pinned at the bottom of the card; the bottom of the left column holds the ParameterPanel.
- **Shared column heights.** The tree is as tall as its content, up to 40% of the column; the details take the rest and never less than `panel-min-details`. A dragged divider overrides this and is remembered. Keyboard: the divider is `role="separator"`, arrow keys move it in 24px steps, double-click resets; minimums `panel-min-tree` and `panel-min-details`.
- **Changes list panel.** Before a comparison the panel shows the two pickers and Compare. Once a comparison exists, the pickers fold into one summary row ("HEAD 7c39967 to working tree") with a ghost Edit button, so the list of changes gets the height. Editing unfolds them again.
- **Phone width.** At `bp-phone` and below the column is an overlay over the viewport, closed by default, `min(92vw, 360px)` wide, opened by a floating button on the right edge. A bottom-sheet design is future work.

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
- An eye at the row's end hides the node's parts in the 3D view and shows them again (`eye.svg`, `eye-off.svg`). An assembly's eye works on all its parts; a single part can then be shown alone. Cmd+click (Ctrl+click off the Mac) shows only the node's parts; again, it goes back to what was hidden before, or shows everything. It does not select the row. Keyboard: H on the focused row, Shift+H to show only it. Parts of their own (the Parts list) have no eye.
- The row under the filter holds "List hardware" (off: purchased parts leave the tree but stay in the 3D view; remembered) and, while parts are hidden, a ghost "Show all (n)".
- Matching text from the tree filter is highlighted in `accent-soft`; non-matching rows hide, ancestors of a match stay.

**Specs**
- Height about 28px (5px vertical padding plus `body` line), radius `radius-sm`, gap 6px.
- Focus ring is drawn inside the row (`outline-offset: -2px`) so the scroll container does not clip it.
- Hover: `surface-hover`. Selected: `accent-soft` fill, `on-accent-soft` text, weight 600, `aria-selected="true"`.
- Eye: `control-h-sm` square, `ink-muted`, always drawn (nothing depends on hover), not a tab stop. A hidden node's name is at 55% opacity.

**The consumer provides** the node data, the expanded set and the selection.

---

# InspectorFacts

The inspector body shows the selected node as a name, its key facts, then sections for checks and handles, and a pinned action bar.

**Use**
- Header: name (`title`), then the kind as a StatusBadge, and the parent as a `caption` ("in slide"). Do not repeat the kind anywhere: not in the caption ("Printed part PrintedPart") and not as a "Class" fact next to the badge. There is no Class row; the code class name (PrintedPart) is the badge's tooltip. Facts follow immediately: label above value, two columns, with human labels and units (see Content fundamentals).
- Sections follow in a fixed order: facts, Strength check (verdict pill and a Run check button), Handles (chips), Connections. Rare or long content (the parts list, print plates) sits in its own section further down and scrolls.
- The action bar is pinned at the bottom: at most two secondary buttons, or one primary and one secondary.
- Selecting something else replaces the content in place; the panel never needs a tab switch.

**Specs**
- Fact label: `caption` in `ink-muted`; value: `body` at weight 500. Grid of two columns, gap 8px by 12px. Numbers use tabular figures.
- Section divider: 1px `line`; section padding `space-3` by `space-4` (`space-3` by 14px in the narrow column). Section title: `body-strong`.
- Handle chip: 1px `line` border, `radius-sm`, `caption`.
- Narrow containers: below 240px of content width a fact stacks its label above its value (use a container query on the panel, not a viewport query). Values wrap (`overflow-wrap: anywhere`); they never clip. Tables in the inspector follow the Table spec and stack the same way.

**The consumer provides** the node's data and a label map for field keys.

---

# SyncStatus

The sync state of the studio against the project sources, at the right of the top bar next to the cog.

**States**
| State | Look | Words |
| --- | --- | --- |
| Up to date | `dot-sm` dot in `success` and `ink-muted` text | "Up to date" |
| Sources changed | Warning pill (`warning-soft`, `on-warning-soft`) holding the dot in `warning`, the words, and a small secondary Reload button inside the same pill | "Sources changed" |
| Reloading | A small spinner instead of the dot, `ink-muted` text | "Reloading..." |
| Unknown | Dot in `ink-muted` (not green) | "Status unknown", with a tooltip saying the studio cannot tell whether sources changed |
| Reload failed | Danger Message-style pill with `circle-alert.svg` and a Retry ghost button | "Could not reload" |

**Use**
- Never show green when the studio cannot tell: Unknown is neutral.
- Every state has a tooltip: Up to date says when the sources were last checked if the studio knows; the others say what the state means.
- Reload is the only action; it is not a primary button. The whole group is `role="status"` so a change is announced once.
- At `bp-phone` and below the words hide for Up to date and Unknown (the dot stays, with a tooltip and an `aria-label`); Sources changed always keeps its words.

**The consumer provides** the state and the reload handler.

---

# SettingsPopover

The popover that opens from the cog in the top bar. It replaces the Settings view.

**Use**
- Anchored below the cog, right aligned, `popover-gap` below the top bar (not touching it) and `inset` from the window edge; width `popover-w`, or the window width minus two `inset` on a phone. `surface` fill, 1px `line`, `radius-lg`, `shadow-pop`, `z-popover`. The cog shows `aria-expanded` and a pressed look while it is open.
- Esc or a click outside closes it. Focus moves into it on open and returns to the cog on close. `wa-popover` does not return focus itself; do it in code.
- Groups, in this order: Appearance (Light, Dark, System as a radiogroup SegmentedControl), Print bed, Largest print height, Gap between parts, Pictures (PNG): the resolution as a radiogroup SegmentedControl, then two checkboxes. Gap `space-5` between groups.
- **A group with one field has no field label**: the group title names it ("Gap between parts", with the unit as the suffix inside the field). A group with two fields (Print bed) labels them "x" and "y". No "Height" under "Largest print height".
- Each group title row ends with a ghost small reset button: `reset.svg` plus the label. The label is "Use the project's default" when the project defines a default; when it does not and the field has a default value (Gap), "Reset to 5 mm", with the value shown. A field whose default is empty (Largest print height) says "Clear", and a group of several options (Pictures) "Reset". The button is disabled when the value already equals the default.
- Changes apply and persist at once; there is no Done button. Validation (a TextField error Message) appears after blur. If the popover closes with an invalid value, the field reverts to the last valid value, so the stored value and the field text never disagree.

**The consumer provides** the current values, the project defaults and the setters.
