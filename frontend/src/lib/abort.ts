/** True for the error a cancelled fetch rejects with (TanStack aborts a query's request when its last observer unmounts). */
export function isAbortError(e: unknown): boolean {
  return typeof e === "object" && e !== null && (e as { name?: unknown }).name === "AbortError";
}
