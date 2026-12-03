import { describe, expect, it } from "bun:test";
import { versionChanged } from "../src/lib/dataVersion";
import { isAbortError } from "../src/lib/abort";

describe("versionChanged", () => {
  it("the first sample only records", () => {
    expect(versionChanged(null, "a")).toBe(false);
  });
  it("same version is no change", () => {
    expect(versionChanged("a", "a")).toBe(false);
  });
  it("a different version is a change", () => {
    expect(versionChanged("a", "b")).toBe(true);
  });
});

describe("isAbortError", () => {
  it("recognises an AbortError DOMException and Error", () => {
    expect(isAbortError(new DOMException("aborted", "AbortError"))).toBe(true);
    const e = new Error("x");
    e.name = "AbortError";
    expect(isAbortError(e)).toBe(true);
  });
  it("rejects everything else", () => {
    expect(isAbortError(new Error("boom"))).toBe(false);
    expect(isAbortError(null)).toBe(false);
    expect(isAbortError("AbortError")).toBe(false);
    expect(isAbortError(new DOMException("x", "NetworkError"))).toBe(false);
  });
});
