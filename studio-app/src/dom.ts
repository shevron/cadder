// What an event is about, with its type checked: the DOM's own types only say EventTarget.

import { required } from "./guards";

/** The element whose listener is running (the event has none afterwards). */
export function listenerOf(event: Event): HTMLElement {
  return required(event.currentTarget instanceof HTMLElement ? event.currentTarget : null, "the event's listener");
}

/** The element where the event happened, if it is one. */
export function targetOf(event: Event): HTMLElement | null {
  return event.target instanceof HTMLElement ? event.target : null;
}

/** The value of the field that the event is from, as text. */
export function valueOf(event: Event): string {
  const { target } = event;
  const value = target && "value" in target ? target.value : null;
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

/** Whether the checkbox that the event is from is checked. */
export function checkedOf(event: Event): boolean {
  const { target } = event;
  return target !== null && "checked" in target && target.checked === true;
}
