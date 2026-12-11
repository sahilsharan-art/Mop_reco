import { afterEach, describe, expect, test } from "bun:test";
import { moneyCr2, money } from "../src/lib/api";
import { setUnit } from "../src/lib/unit";

afterEach(() => setUnit("full"));

describe("moneyCr2 (Store Exposure)", () => {
  test("Crore is always two decimals, a small amount included", () => {
    setUnit("crore");
    expect(moneyCr2(150_000_00)).toBe("Rs 1.50 Cr");
    expect(moneyCr2(10_000)).toBe("Rs 0.00 Cr");
    expect(moneyCr2(69_000)).toBe("Rs 0.01 Cr");
  });
  test("a small negative never reads -0.00", () => {
    setUnit("crore");
    expect(moneyCr2(-24_000)).toBe("Rs 0.00 Cr");
    expect(moneyCr2(-2_400_000)).toBe("Rs -0.24 Cr");
  });
  test("full-rupee mode is the exact figure, as everywhere else", () => {
    setUnit("full");
    expect(moneyCr2(1234.5)).toBe(money(1234.5));
  });
  test("the shared money() keeps its four decimals under a lakh in Crore (other screens)", () => {
    setUnit("crore");
    expect(money(69_000)).toBe("Rs 0.0069 Cr");
  });
  test("not a number is a dash", () => {
    expect(moneyCr2(undefined)).toBe("—");
  });
});

describe("displayCr2 (generic tables)", () => {
  test("a money column is two decimals in Crore, a count and a text are untouched", async () => {
    const { displayCr2 } = await import("../src/lib/api");
    setUnit("crore");
    expect(displayCr2(50_000, "digital_sale")).toBe("Rs 0.01 Cr");
    expect(displayCr2(-3_000, "cash_expense_income")).toBe("Rs 0.00 Cr");
    expect(displayCr2("ABD", "store")).toBe("ABD");
    setUnit("full");
    expect(displayCr2(50_000, "digital_sale")).toBe(money(50_000));
  });
});
