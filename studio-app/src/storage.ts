// The studio's settings in localStorage: one object, whose keys belong to the store (store.ts), the theme
// (theme.ts) and the shell's layout (layout.ts). Each checks what it reads: an older version, or the user, may
// have written it.

import { isRecord } from "./guards";

const SETTINGS_KEY = "cadder-studio-settings";

/** The stored settings; none if there are none, or the storage is unavailable. */
export function storedSettings(): Record<string, unknown> {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}");
    return isRecord(saved) ? saved : {};
  } catch {
    return {};
  }
}

/** Store the settings in `changes`, and keep the others. */
export function storeSettings(changes: Record<string, unknown>): void {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...storedSettings(), ...changes }));
  } catch {
    // storage is unavailable: the settings last until the page is closed
  }
}

export function isPair(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && value.every((x) => typeof x === "number");
}

/** A stored setting that is on or off. */
export function flag(value: unknown, otherwise: boolean): boolean {
  return typeof value === "boolean" ? value : otherwise;
}
