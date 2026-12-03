import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { getSeenVersion, setSeenVersion } from "./queryClient";

/** False for the first sample (it only records); true when the server's data version differs from the last one seen. */
export function versionChanged(prev: string | null, next: string): boolean {
  return prev !== null && prev !== next;
}

const POLL_MS = 60_000;

/** Any change to cached figures (a match, refund, remark, upload, master edit, new run - by anyone) refreshes the screens within a minute. */
export function useDataVersionWatcher(): void {
  const queryClient = useQueryClient();
  useEffect(() => {
    let stopped = false;
    async function poll() {
      if (stopped || typeof document === "undefined" || document.visibilityState !== "visible") return;
      try {
        const { version } = await api<{ run_id: number | null; version: string }>("/data-version");
        if (stopped) return;
        if (versionChanged(getSeenVersion(), version)) {
          void queryClient.invalidateQueries({ queryKey: ["screen"] });
          void queryClient.invalidateQueries({ queryKey: ["notices"] });
        }
        setSeenVersion(version);
      } catch {
        /* never throws: a failed poll is simply tried again; a 401 is handled by the existing sign-in flow */
      }
    }
    void poll();
    const timer = setInterval(() => void poll(), POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void poll();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [queryClient]);
}
