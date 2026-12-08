The foundation task is done (tokens, themes, wa-theme.css). This task builds the SHARED UI PRIMITIVES and fixes the known visual inconsistencies. It still does not change the layout or the information architecture: the tree, 3D viewport and info panel stay where they are, and Settings stays a tab. The shell rework (floating panels, dock, top bar) is the next task and will be built from the primitives made here.

## Update the design files first
The updated design files are in `docs/studio-redesign/` (the source of truth). Copy `tokens.css`, `DESIGN.md` and `components.md` from there over the working copies in `design/` (create `design/components.md`; `design/` is where the app imports from). What changed:
- `design/tokens.css`: regenerated. `--model-selection` is now a fixed saturated blue (`#2266ff`) in both themes, and there are new `--text-*` font-size variables.
- `design/DESIGN.md`: now describes selection rendering and the diff view modes.
- `design/components.md`: NEW. The spec for each primitive below. Read it fully.

## Do

1. **3D selection.** In `viewer.ts` use `--model-selection` and draw selection as an edge outline plus a light tint (about 0.2 of the old emissive amount), so a selected part keeps its own color in both themes. In the diff viewer's Overlay mode, color parts that exist only before with `--diff-removed` and only after with `--diff-added`, translucent. Swipe, Before and After show true model colors. Replace the four remaining light-color literals only if there is an obvious token; otherwise leave them and say so.

2. **Primitives.** Create `src/ui.ts` (Lit template helpers, light DOM like the rest of the app) and put their CSS in `src/ui.css`, using tokens only (use the new `--text-*` variables for sizes). Build, per `design/components.md` (copied from `docs/studio-redesign/components.md`):
   - **Button**: primary, secondary, ghost, small. Use `wa-button` with `variant`/`appearance` set as the Button spec says (`wa-button` defaults are not used anywhere). Downloads (BOM CSV, STL, plates ZIP) become secondary buttons, not underlined links.
   - **Toggle**: one style for all toggle buttons (the viewport toolbar buttons in Browse and Changes, the `.fem-pictures` chips), `aria-pressed`, panel variant (`accent-soft`) for now. The dark dock variant comes with the shell task.
   - **SegmentedControl**: the top-bar Browse / Changes / Settings tabs and the Changes view-mode buttons. Keep `aria-current="page"` for the nav.
   - **StatusBadge**: one vocabulary for kind badges, FEM verdicts, sync state and change types, with the + / − / ~ sign on change types. Replace both `.fem-status` and `.badge`.
   - **Message**: one pattern for errors, warnings and success (icon plus sentence, soft fill, `on-*-soft` text). It replaces `.error`, `.fem-error`, `.diff-error` and the hand-made boxes; use `wa-callout` underneath if that themes cleanly, otherwise plain markup.
   - **Slider**: use `wa-slider` everywhere and remove the native `input[type=range]` instances in Changes (opacity and section).
   - **TreeRow**: selected row uses `accent-soft` and `on-accent-soft` through `::part` on `wa-tree-item`; printed dot uses `--printed`.

3. **Content rules.** Add one `labels.ts` mapping field keys to human labels (`material_axis` -> "Material axis", unknown keys: replace underscores, capitalize) and use it in the part info, handles and connections tables. Show units with a space (`20 mm`, `2.5 g`, `1.94 cm³`). Dimensions use `×` with the unit at the end. No layout change; only text.

4. **Accessibility.** Make BOM rows keyboard operable (focusable, Enter opens the part). Give the 3D canvas an `aria-label`. Keep the 2px focus ring on every new element. Where the dialog or any custom element needed a label, add it.

## Don't
- Don't move, add or remove panels, tabs or screens. Don't change the store, routing or API.
- Don't invent colors, sizes or radii. If a token is missing, list it in the report.
- Don't edit `design/*` or `docs/studio-redesign/*` by hand, other than the copy step above.

## Verify
- `npm run typecheck`, `make studio` and the report build pass.
- Light and dark screenshots into `docs/audit/screenshots/after-primitives/` of: Browse with an assembly and a part selected (selection visible on a shaded part), a part with a FEM result if the fixture can produce one (otherwise say so), the plates view, Changes with a comparison loaded (use the second git revision or a stash so there is a real diff; if that is not possible say so), Changes in Overlay mode, Settings, and the FEM picture dialog if reachable.
- Count: remaining native range inputs (should be 0), remaining distinct button styles, remaining error patterns (should be 1).

## Report (short, final reply)
What changed, anything in the design files that conflicted with how the code works, missing tokens, and screens you could not capture. No diffs.
