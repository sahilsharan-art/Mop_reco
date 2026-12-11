import { describe, expect, test } from "bun:test";
import { monthOptions, monthRange, selectedMonth } from "../src/lib/monthFilter";

const FROM = "2026-04-01";
const TO = "2026-11-14";

describe("monthOptions", () => {
  test("lists every month from the run's first date to the March that closes its financial year, oldest first", () => {
    const o = monthOptions(FROM, TO);
    expect(o.map((x) => x.value)).toEqual(["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]);
    expect(o[0].label).toBe("April 2026");
  });
  test("crosses a year end", () => {
    expect(monthOptions("2026-11-20", "2027-02-03").map((x) => x.value)).toEqual(["2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]);
  });
  test("nothing offered for missing or reversed dates", () => {
    expect(monthOptions("", TO)).toEqual([]);
    expect(monthOptions(TO, FROM)).toEqual([]);
  });
});

describe("monthRange", () => {
  test("a whole month", () => {
    expect(monthRange("2026-07", FROM, TO)).toEqual({ date_from: "2026-07-01", date_to: "2026-07-31" });
  });
  test("February in a non-leap year ends on the 28th", () => {
    expect(monthRange("2027-02", "2027-01-01", "2027-03-31")).toEqual({ date_from: "2027-02-01", date_to: "2027-02-28" });
  });
  test("a part-loaded month is clamped to the run, never outside it", () => {
    expect(monthRange("2026-11", FROM, TO)).toEqual({ date_from: "2026-11-01", date_to: "2026-11-14" });
    expect(monthRange("2026-04", "2026-04-10", TO)).toEqual({ date_from: "2026-04-10", date_to: "2026-04-30" });
  });
  test("a month after the run is the whole calendar month, so it can be chosen before its data arrives", () => {
    expect(monthRange("2026-12", FROM, TO)).toEqual({ date_from: "2026-12-01", date_to: "2026-12-31" });
    expect(monthRange("2027-03", FROM, TO)).toEqual({ date_from: "2027-03-01", date_to: "2027-03-31" });
  });
  test("a month before the run, or a bad value, gives nothing", () => {
    expect(monthRange("2026-03", FROM, TO)).toBeNull();
    expect(monthRange("junk", FROM, TO)).toBeNull();
  });
});

describe("year end", () => {
  test("a run ending in March stops at that March; one ending in April runs to the next", () => {
    expect(monthOptions("2026-04-01", "2027-03-10").at(-1)?.value).toBe("2027-03");
    expect(monthOptions("2026-04-01", "2026-04-30").at(-1)?.value).toBe("2027-03");
    expect(monthOptions("2027-01-01", "2027-02-10").at(-1)?.value).toBe("2027-03");
  });
});

describe("selectedMonth", () => {
  test("a future month reads as that month", () => {
    expect(selectedMonth("2026-12-01", "2026-12-31", FROM, TO)).toBe("2026-12");
  });
  test("empty or whole range reads as all months", () => {
    expect(selectedMonth("", "", FROM, TO)).toBe("");
    expect(selectedMonth(FROM, TO, FROM, TO)).toBe("");
  });
  test("the dates of a month read as that month, including a clamped last month", () => {
    expect(selectedMonth("2026-07-01", "2026-07-31", FROM, TO)).toBe("2026-07");
    expect(selectedMonth("2026-11-01", "2026-11-14", FROM, TO)).toBe("2026-11");
  });
  test("any other dates are custom, never a month they do not match", () => {
    expect(selectedMonth("2026-07-05", "2026-07-31", FROM, TO)).toBe("custom");
    expect(selectedMonth("2026-07-01", "2026-08-31", FROM, TO)).toBe("custom");
  });
});

