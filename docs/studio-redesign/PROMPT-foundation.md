I'm redesigning cadder studio's web interface (`studio-app/`). A design system has been prepared and copied into this repo's `design/` folder (see below). This task is the FOUNDATION only: adopt the design tokens and theme support under the existing layout. Do not change the layout, the information architecture or any behavior yet; the layout rework is a later task.

## What's provided
Copy the files I'm giving you into the repo first (they are in `docs/studio-redesign/`; copy them into `design/`, with the icons in `design/icons/`):
- `design/tokens.css`: generated CSS custom properties (light, dark, system), spacing, radius, sizes, z-index, type styles. Do not edit by hand.
- `design/DESIGN.md`: the visual language: principles, color roles, typography, layout, interaction states, accessibility rules. Read it fully before starting.
- `design/icons/*.svg`: the icon set (stroke uses `currentColor`) and a placeholder logo mark.

## Do
1. **Load the tokens.** Import `design/tokens.css` in the studio and report entry points so it applies to both builds (including the single-file `report.html`, which must stay inlinable and within its chunk budget). Set `data-theme` on `<html>` from a stored preference: `light`, `dark` or `system` (default `system`). Keep storage in the existing `localStorage["cadder-studio-settings"]` object. Do not build the settings UI for it yet; expose a small `setTheme()` helper in `store.ts` and use it from a temporary dev-only control or the console.
2. **Replace literals with tokens in `src/style.css`.** Every hex color, font size, radius, gap/padding that corresponds to a token should use the token. Map the 37 existing hex colors onto the token roles (see DESIGN.md "Color"); near-duplicates (the four blues, four greens, four reds, three ambers) collapse into one role each. Where a value has no matching token, don't invent one: list it in your report.
3. **Make Web Awesome follow the tokens.** The app loads Web Awesome's `layers.css` and default theme. Map the relevant `--wa-*` variables (brand color, focus ring, surfaces, text colors, border radius, spacing, font family) onto our tokens in one small file (`src/wa-theme.css`), so `wa-button`, `wa-input`, `wa-slider`, `wa-tree`, `wa-callout`, `wa-dialog` and `wa-split-panel` pick up both themes. Look up the actual variable names in the installed Web Awesome version; do not guess them. Note any component that can't be themed through variables.
4. **Tokenize the 3D scene.** Part-kind colors, selection highlight, joint colors, diff colors, the legend swatches and the viewport clear color currently live as literals in `viewer.ts`, `diffviewer.ts` and `changes.ts`. Read them from the `--model-*`, `--joint-*`, `--diff-*` and `--viewport` tokens via `getComputedStyle(document.documentElement)` and refresh them when the theme changes (listen for a theme-change event from the store and for the `prefers-color-scheme` media query when `system`). Replace the inline `style="background:#…"` swatches with token classes.
5. **Unify duplicates only where it is purely visual.** The four button looks, the two slider implementations, the three error patterns and the two status vocabularies are known inconsistencies. In this task only restyle them with tokens; don't merge components or change markup beyond what theming needs. Record them in the report.
6. **Accessibility basics that belong to theming:** a visible 2px `--focus` ring on every focusable element, `aria-pressed` on the toggle buttons that only use a `.on` class today, `aria-current` on the active tab, `aria-label` on icon-only controls. Check that text meets 4.5:1 in both themes on the screens you touched.

## Don't
- Don't change layout, routing, store behavior, API calls or the Python side.
- Don't add dependencies without telling me. A self-hosted Inter font is optional; the stack falls back to the system font, so skip it unless it is trivial and fits the single-file report budget.
- Don't edit `design/tokens.css`. If a token is missing or wrong, tell me and I'll update the design system.

## Verify
- `npm run typecheck` and the build (`make studio`) pass, including the report build.
- Run the studio on the fixture project in both themes and take screenshots of: Browse (assembly and part selected), Changes (empty), Settings. Save them to `docs/audit/screenshots/after-foundation/`. If Playwright isn't available, use the built-in browser pane as before.
- Confirm there are no remaining hex colors in `src/style.css`, and count the remaining literals in the TypeScript files (should be zero for colors).

## Report (in your final reply, short)
Summary of what changed, the list of literals that had no matching token, the Web Awesome components that couldn't be fully themed, and anything in DESIGN.md that conflicted with how the code actually works. Don't paste diffs.
