import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { QueryClient } from "@tanstack/react-query";
import { apiQuery, noticesQuery, screenQuery, type Filter } from "../src/lib/api";
import { makeQueryClient } from "../src/lib/queryClient";
import {
  cmsPath, exceptionBillsPath, exceptionStripPath, floatPath, matchingPath, refundsPath, screenPath, summaryTablesPath, taskStoresPath, taskTypesPath,
} from "../src/lib/paths";
import { SCREEN_ORDER, prefetchScreen, resumePrefetch, scheduleIdlePrefetch, screenKeyForPath, screenQueries, suspendPrefetch, type ScreenKey } from "../src/lib/prefetch";

const f: Filter = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "", region: "", cluster: "" };
const keys = (screen: ScreenKey, filter = f) => screenQueries(screen, filter).map((q) => JSON.stringify(q.queryKey));
const screenKey = (path: string) => JSON.stringify(screenQuery(path).queryKey);
const apiKey = (path: string) => JSON.stringify(apiQuery<unknown>(path).queryKey);

describe("screenQueries: the first-open queries of each screen, keyed exactly as the screen keys them", () => {
  it("summary: the matrix, the tables, the task types, the exception strip and the notices (not the collapsed by-date section)", () => {
    expect(keys("summary")).toEqual([
      screenKey(screenPath("summary", f)),
      apiKey(summaryTablesPath(f)),
      apiKey(taskTypesPath(f)),
      apiKey(exceptionStripPath(f)),
      JSON.stringify(noticesQuery(f).queryKey),
    ]);
    expect(keys("summary").join("|")).not.toContain("by-date");
  });
  it("tasks: the register page 0, the type table and the store-wise summary", () => {
    expect(keys("tasks")).toEqual([screenKey(screenPath("tasks", f)), apiKey(taskTypesPath(f)), apiKey(taskStoresPath(f))]);
    expect(keys("tasks")[0]).toContain("/tasks?run_id=7");
    expect(keys("tasks")[1]).toContain("/summary/task-types?");
    expect(keys("tasks")[2]).toContain("/summary/task-stores?");
  });
  it("cash, float, exceptions, cms, matching, refunds: the screen's main read", () => {
    expect(keys("cash")).toEqual([screenKey(screenPath("cash", f))]);
    expect(keys("float")).toEqual([apiKey(floatPath(f))]);
    expect(keys("exceptions")).toEqual([apiKey(exceptionBillsPath(f))]);
    expect(keys("cms")).toEqual([screenKey(cmsPath(f))]);
    expect(keys("matching")).toEqual([screenKey(matchingPath(f))]);
    expect(keys("refunds")).toEqual([screenKey(refundsPath(f))]);
  });
  it("every key follows the filter", () => {
    const other = { ...f, store: "ABD" };
    for (const k of SCREEN_ORDER) expect(keys(k, other)).not.toEqual(keys(k));
  });
  it("every query has a function to run", () => {
    for (const k of SCREEN_ORDER) for (const q of screenQueries(k, f)) expect(typeof q.queryFn).toBe("function");
  });
});

describe("screenKeyForPath", () => {
  it("maps the prefetched screens and nothing else", () => {
    expect(screenKeyForPath("/tasks")).toBe("tasks");
    expect(screenKeyForPath("/cms")).toBe("cms");
    for (const to of ["/uploads", "/masters", "/runs", "/users", "/nope"]) expect(screenKeyForPath(to)).toBeNull();
  });
  it("SCREEN_ORDER lists every key once", () => {
    expect(new Set(SCREEN_ORDER).size).toBe(SCREEN_ORDER.length);
    expect(SCREEN_ORDER.length).toBe(8);
  });
});

describe("prefetchScreen", () => {
  const realFetch = globalThis.fetch;
  let urls: string[] = [];
  let mode: "ok" | "fail" = "ok";
  beforeEach(() => {
    urls = [];
    mode = "ok";
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      urls.push(String(input));
      return mode === "ok" ? new Response(JSON.stringify({ rows: [] }), { status: 200 }) : new Response(JSON.stringify({ detail: "boom" }), { status: 500 });
    }) as typeof fetch;
  });
  afterEach(() => {
    globalThis.fetch = realFetch;
  });

  it("requests every query of the screen once", async () => {
    const qc = makeQueryClient();
    await prefetchScreen(qc, "tasks", f);
    expect(urls.length).toBe(3);
    expect(urls.some((u) => u.startsWith("/api/mop/tasks?"))).toBe(true);
    expect(urls.some((u) => u.startsWith("/api/mop/summary/task-types?"))).toBe(true);
    expect(urls.some((u) => u.startsWith("/api/mop/summary/task-stores?"))).toBe(true);
    // the data now sits under the key the screen reads
    expect(qc.getQueryData(screenQuery(screenPath("tasks", f)).queryKey)).toEqual({ rows: [] });
  });
  it("does not ask again while the data is still fresh", async () => {
    const qc = makeQueryClient();
    await prefetchScreen(qc, "summary", f);
    const first = urls.length;
    expect(first).toBe(5);
    await prefetchScreen(qc, "summary", f);
    expect(urls.length).toBe(first);
  });
  it("asks again for a different filter", async () => {
    const qc = makeQueryClient();
    await prefetchScreen(qc, "cash", f);
    await prefetchScreen(qc, "cash", { ...f, store: "ABD" });
    expect(urls.length).toBe(2);
  });
  it("does not throw when a request fails", async () => {
    mode = "fail";
    const qc = makeQueryClient();
    await prefetchScreen(qc, "float", f);
    expect(urls.length).toBe(1);
    expect(qc.getQueryData(apiQuery<unknown>(floatPath(f)).queryKey)).toBeUndefined();
  });
  it("does not throw when the network itself fails", async () => {
    globalThis.fetch = (async () => {
      throw new TypeError("network down");
    }) as typeof fetch;
    const r = await prefetchScreen(makeQueryClient(), "summary", f);
    expect(r.unauthorized).toBe(false);
  });
  it("reports unauthorized when a request answers 401, and not for other failures", async () => {
    expect((await prefetchScreen(makeQueryClient(), "cash", f)).unauthorized).toBe(false);
    globalThis.fetch = (async () => new Response(JSON.stringify({ detail: "no" }), { status: 401 })) as typeof fetch;
    expect((await prefetchScreen(makeQueryClient(), "cash", f)).unauthorized).toBe(true);
    globalThis.fetch = (async () => new Response(JSON.stringify({ detail: "x" }), { status: 500 })) as typeof fetch;
    expect((await prefetchScreen(makeQueryClient(), "cash", f)).unauthorized).toBe(false);
  });
  it("does nothing while suspended (sign-out) and works again after resume", async () => {
    suspendPrefetch();
    try {
      const r = await prefetchScreen(makeQueryClient(), "summary", f);
      expect(urls.length).toBe(0);
      expect(r.unauthorized).toBe(false);
    } finally {
      resumePrefetch();
    }
    await prefetchScreen(makeQueryClient(), "cash", f);
    expect(urls.length).toBe(1);
  });
});

describe("scheduleIdlePrefetch", () => {
  /** A hand-driven clock and idle queue, so nothing here waits for real time. */
  function harness(over: { saveData?: boolean; slow?: boolean; unauthorizedOn?: ScreenKey } = {}) {
    const clock = { now: 0, busy: false };
    const timers: { cb: () => void; ms: number; live: boolean }[] = [];
    const idle: { cb: () => void; live: boolean }[] = [];
    const started: ScreenKey[] = [];
    let inFlight = 0;
    let maxInFlight = 0;
    const finishers: (() => void)[] = [];
    const env = {
      setTimeout: (cb: () => void, ms: number) => {
        const t = { cb, ms, live: true };
        timers.push(t);
        return () => {
          t.live = false;
        };
      },
      requestIdle: (cb: () => void) => {
        const t = { cb, live: true };
        idle.push(t);
        return () => {
          t.live = false;
        };
      },
      saveData: () => over.saveData ?? false,
      isBusy: () => clock.busy,
      now: () => clock.now,
      retryMs: 1000,
      giveUpMs: 60_000,
      prefetch: (_qc: QueryClient, screen: ScreenKey, _filter: Filter) => {
        started.push(screen);
        inFlight++;
        maxInFlight = Math.max(maxInFlight, inFlight);
        return new Promise<{ unauthorized: boolean }>((resolve) => {
          const done = () => {
            inFlight--;
            resolve({ unauthorized: over.unauthorizedOn === screen });
          };
          if (over.slow) finishers.push(done);
          else done();
        });
      },
      delayMs: 2000,
    };
    const fireTimers = () => {
      for (const t of timers.filter((x) => x.live)) {
        t.live = false;
        t.cb();
      }
    };
    const fireIdle = () => {
      const t = idle.find((x) => x.live);
      if (t) {
        t.live = false;
        t.cb();
      }
      return !!t;
    };
    const tick = () => new Promise((r) => setTimeout(r, 0));
    return { env, clock, timers, idle, started, fireTimers, fireIdle, tick, finishers, maxInFlight: () => maxInFlight };
  }
  const qc = new QueryClient();

  it("waits 2 seconds and does nothing before the browser is idle", () => {
    const h = harness();
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    expect(h.timers.length).toBe(1);
    expect(h.timers[0].ms).toBe(2000);
    expect(h.started).toEqual([]);
    expect(h.fireIdle()).toBe(false);
    h.fireTimers();
    expect(h.started).toEqual([]); // asked the browser for an idle slot, nothing started yet
    expect(h.fireIdle()).toBe(true);
    expect(h.started.length).toBe(1);
  });

  it("prefetches the other screens one by one, in navigation order, never the current one", async () => {
    const h = harness();
    scheduleIdlePrefetch(qc, "tasks", f, h.env);
    h.fireTimers();
    while (h.fireIdle()) await h.tick();
    expect(h.started).toEqual(SCREEN_ORDER.filter((k) => k !== "tasks"));
    expect(h.started).not.toContain("tasks");
  });

  it("never has two screens in flight at the same time", async () => {
    const h = harness({ slow: true });
    scheduleIdlePrefetch(qc, null, f, h.env);
    h.fireTimers();
    h.fireIdle();
    expect(h.started.length).toBe(1);
    expect(h.fireIdle()).toBe(false); // the next slot is not even requested until the first screen settles
    h.finishers.shift()!();
    await h.tick();
    expect(h.fireIdle()).toBe(true);
    expect(h.started.length).toBe(2);
    expect(h.maxInFlight()).toBe(1);
  });

  it("goes on to the next screen even when one fails", async () => {
    const h = harness();
    let calls = 0;
    const env = {
      ...h.env,
      prefetch: () => {
        calls++;
        return Promise.reject(new Error("x"));
      },
    };
    scheduleIdlePrefetch(qc, "summary", f, env);
    h.fireTimers();
    for (let i = 0; i < 3; i++) {
      h.fireIdle();
      await h.tick();
    }
    expect(calls).toBe(3);
  });

  it("stops after cancel, before and during the run", async () => {
    const h = harness();
    const cancel = scheduleIdlePrefetch(qc, "summary", f, h.env);
    cancel();
    h.fireTimers();
    expect(h.fireIdle()).toBe(false);
    expect(h.started).toEqual([]);

    const h2 = harness();
    const cancel2 = scheduleIdlePrefetch(qc, "summary", f, h2.env);
    h2.fireTimers();
    h2.fireIdle();
    await h2.tick();
    expect(h2.started.length).toBe(1);
    cancel2();
    expect(h2.fireIdle()).toBe(false);
    expect(h2.started.length).toBe(1);
  });

  it("does not start while other queries are fetching, retries every second, and starts once idle", async () => {
    const h = harness();
    h.clock.busy = true;
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    h.fireTimers(); // the 2 s delay
    expect(h.fireIdle()).toBe(true); // the idle slot arrives, but the app is busy
    expect(h.started).toEqual([]);
    expect(h.timers.filter((t) => t.live).map((t) => t.ms)).toEqual([1000]); // a plain retry timer, no idle request yet
    expect(h.idle.some((t) => t.live)).toBe(false);
    for (let i = 0; i < 3; i++) {
      h.clock.now += 1000;
      h.fireTimers();
      h.fireIdle();
      expect(h.started).toEqual([]);
    }
    h.clock.busy = false;
    h.clock.now += 1000;
    h.fireTimers();
    h.fireIdle();
    await h.tick();
    expect(h.started).toEqual(["tasks"]);
  });

  it("gives up quietly after 60 seconds of waiting", () => {
    const h = harness();
    h.clock.busy = true;
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    h.fireTimers();
    h.fireIdle();
    for (let i = 0; i < 70; i++) {
      h.clock.now += 1000;
      h.fireTimers();
      h.fireIdle();
    }
    expect(h.started).toEqual([]);
    expect(h.timers.some((t) => t.live)).toBe(false);
    expect(h.idle.some((t) => t.live)).toBe(false);
  });

  it("checks busy before every step, and the wait budget starts again for each step", async () => {
    const h = harness();
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    h.fireTimers();
    h.fireIdle();
    await h.tick();
    expect(h.started.length).toBe(1);
    h.clock.busy = true; // the visible page starts a request between two steps
    h.fireIdle();
    expect(h.started.length).toBe(1);
    h.clock.busy = false;
    h.clock.now += 1000;
    h.fireTimers();
    h.fireIdle();
    await h.tick();
    expect(h.started.length).toBe(2);
  });

  it("stops the whole queue as soon as a step reports unauthorized", async () => {
    const h = harness({ unauthorizedOn: "tasks" });
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    h.fireTimers();
    while (h.fireIdle()) await h.tick();
    expect(h.started).toEqual(["tasks"]);
  });

  it("starts nothing while prefetching is suspended", () => {
    const h = harness();
    scheduleIdlePrefetch(qc, "summary", f, h.env);
    h.fireTimers();
    suspendPrefetch();
    try {
      h.fireIdle();
      expect(h.started).toEqual([]);
    } finally {
      resumePrefetch();
    }
  });

  it("does nothing at all when the connection asks to save data", () => {
    const h = harness({ saveData: true });
    const cancel = scheduleIdlePrefetch(qc, "summary", f, h.env);
    expect(h.timers.length).toBe(0);
    expect(h.idle.length).toBe(0);
    cancel();
    expect(h.started).toEqual([]);
  });
});

describe("Workspace wiring (source check)", () => {
  const text = readFileSync(new URL("../src/components/Workspace.tsx", import.meta.url), "utf8");
  it("every nav link warms its screen on hover, focus, touch and click", () => {
    for (const h of ["onMouseEnter", "onFocus", "onTouchStart", "onClick"]) expect(text).toContain(h);
    expect(text).toContain("prefetchScreen(");
    expect(text).toContain("screenKeyForPath(");
  });
  it("the idle prefetch is armed by an effect that cancels on cleanup", () => {
    expect(text).toContain("scheduleIdlePrefetch(");
  });
  it("sign-out suspends prefetching first, and a failed sign-out or a fresh mount resumes it", () => {
    expect(text).toContain("suspendPrefetch()");
    expect(text).toContain("resumePrefetch()");
    expect(text.indexOf("suspendPrefetch()")).toBeLessThan(text.indexOf("qc.clear()"));
  });
  it("route preloading stays off", () => {
    expect(text).not.toContain("preload=");
  });
});
