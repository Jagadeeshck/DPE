import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLiveRefresh } from "./useLiveRefresh";
function setHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}
describe("useLiveRefresh", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setHidden(false);
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  it("refreshes on the interval", () => {
    const fn = vi.fn();
    renderHook(() => useLiveRefresh(fn, 5));
    vi.advanceTimersByTime(15000);
    expect(fn).toHaveBeenCalledTimes(3);
  });
  it("stops while the document is hidden and refreshes when visible again", () => {
    const fn = vi.fn();
    renderHook(() => useLiveRefresh(fn, 5));
    setHidden(true);
    vi.advanceTimersByTime(60000);
    expect(fn).not.toHaveBeenCalled();
    setHidden(false);
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(5000);
    expect(fn).toHaveBeenCalledTimes(2);
  });
  it("does not start a timer when mounted hidden, and clears on unmount", () => {
    setHidden(true);
    const fn = vi.fn();
    const { unmount } = renderHook(() => useLiveRefresh(fn, 5));
    vi.advanceTimersByTime(20000);
    expect(fn).not.toHaveBeenCalled();
    setHidden(false);
    unmount();
    vi.advanceTimersByTime(20000);
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
