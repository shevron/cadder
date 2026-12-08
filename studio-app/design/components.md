# Component guidelines

Specs for the shared UI primitives. Token names refer to design/tokens.css.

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

**Implementation note.** In the Lit and Web Awesome app the three weights are `wa-button` with `variant="brand"` and `appearance="filled"` (primary), `appearance="outlined"` (secondary) and `appearance="plain"` (ghost). The default `wa-button` look is a loud neutral fill and is not used. Native buttons in the toolbar and the dock follow the dock and toggle specs, not this one.

**The consumer provides** the click handler, the label, and `aria-label` when the button holds only an icon.

---

# SegmentedControl

A segmented control switches between two to four peer views or options, such as Browse / Changes in the top bar or Light / Dark / System in Settings.

**Use**
- For switching the whole view or a mutually exclusive setting. Not for toggling independent options (use a toggle button) and not for more than four choices.
- The top bar uses it for Browse and Changes. Settings is not a segment; it is the cog button.

**Specs**
- Track: `surface-sunken`, radius `radius-md`, 3px padding, 2px gap. Segment: radius `radius-sm`, padding 5px by `space-4`, text `body`.
- Active segment: `surface` fill, `ink` text at weight 600, `shadow-segment`. Inactive: transparent, `ink-muted` text.
- In the top bar mark the active one with `aria-current="page"`. In a settings group use `role="radiogroup"` with `role="radio"` and `aria-checked`.

**The consumer provides** the options and the selection state.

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

# StatusBadge

Status badges are the single vocabulary for short states: kind of node, FEM verdict, sync state and change type.

**Use**
- Replace every ad-hoc badge, chip and colored word. A state is always words plus color; change types also carry a sign.
- Kinds: Assembly (`accent-soft`), Printed part (`printed-soft`). FEM verdicts: Never checked (`surface-sunken`), PASS (`success-soft`), MARGINAL and Stale (`warning-soft`), FAIL (`danger-soft`). Sync: a dot (`success`, `warning`) plus text.
- Change types: a 20px square sign badge, + on `diff-added`, − on `diff-removed`, ~ on `diff-modified`, glyph in `on-diff`; the label beside it is plain text. Removed meshes are drawn dashed, not filled.

**Specs**
- Pill: `radius-pill`, padding 2px by 9px, text `caption` at weight 600. Text color is always the `on-*-soft` partner of its fill.
- Sign badge: 20px square, `radius-sm`, weight 700.
- Messages (callouts) use the same fills with an icon and a sentence, at `radius-md` and `space-3` padding.

**The consumer provides** the state name and the label text.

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

**The consumer provides** the node's data and a label map for field keys.
