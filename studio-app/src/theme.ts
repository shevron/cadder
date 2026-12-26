// The color theme: `data-theme` on <html> ("light", "dark" or "system", which follows the
// operating system), kept in the studio's settings object in localStorage, plus what the 3D
// scenes need to follow it: tokens read from the computed style, and a change event.
// It has no dependencies, so the single-file report can use it too.

export type Theme = "light" | "dark" | "system";

const SETTINGS_KEY = "cadder-studio-settings"; // the store's settings object (store.ts)
const THEMES: readonly Theme[] = ["light", "dark", "system"];
const EVENT = "cadder-theme-change";
const dark = window.matchMedia("(prefers-color-scheme: dark)");

/** The stored preference ("system" when there is none). */
export function storedTheme(): Theme {
  try {
    const value = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}").theme;
    return THEMES.includes(value) ? value : "system";
  } catch {
    return "system";
  }
}

/** Set the theme: the page, and the stored preference. Views listen with onThemeChange. */
export function applyTheme(theme: Theme, store = true): void {
  document.documentElement.dataset.theme = theme;
  if (store) {
    try {
      const settings = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}");
      localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...settings, theme }));
    } catch {
      // storage is unavailable: the theme lasts until the page is closed
    }
  }
  announce();
}

function announce(): void {
  // after the style recalculation, so the tokens read the new values
  requestAnimationFrame(() => window.dispatchEvent(new Event(EVENT)));
}

/** The theme the page shows now: "light" or "dark" (the system's when the preference is "system"). */
export function shownTheme(): "light" | "dark" {
  const theme = document.documentElement.dataset.theme;
  return theme === "dark" || (theme !== "light" && dark.matches) ? "dark" : "light";
}

/** Call back when the shown theme (or its colors) change; returns the unsubscribe function. */
export function onThemeChange(callback: () => void): () => void {
  window.addEventListener(EVENT, callback);
  return () => window.removeEventListener(EVENT, callback);
}

/** A design token's value (`token("--viewport")`), as the page computes it now. */
export function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Applied when the module loads, before anything is drawn.
applyTheme(storedTheme(), false);
dark.addEventListener("change", () => {
  if (document.documentElement.dataset.theme === "system") {
    announce();
  }
});
