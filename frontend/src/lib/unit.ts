import { useSyncExternalStore } from "react";
/** The Amounts switch: "full" (the exact rupee figure, the default) or "crore". Kept per viewer in the browser; never sent to the server. */
export type Unit = "full" | "crore";
const KEY = "mop_v2_unit";
let unit: Unit = "full";
try { if (typeof localStorage !== "undefined" && localStorage.getItem(KEY) === "crore") unit = "crore"; } catch { /* storage blocked: the default stands */ }
const listeners = new Set<() => void>();
export const currentUnit = (): Unit => unit;
export function setUnit(next: Unit) {
  if (next === unit) return;
  unit = next;
  try { localStorage.setItem(KEY, next); } catch { /* not persisted; still applied for this page */ }
  listeners.forEach((l) => l());
}
export function useUnit(): Unit {
  return useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l); }; }, () => unit, () => "full" as Unit);
}
