import { useEffect, useRef } from "react";
export const DEFAULT_REFRESH_SECONDS = 15;
/**
 * Calls `fn` every `intervalSeconds` while the page is visible. The timer is cleared while
 * `document.hidden` is true, and a refresh runs when the page becomes visible again.
 */
export function useLiveRefresh(fn: () => void, intervalSeconds: number = DEFAULT_REFRESH_SECONDS): void {
  const latest = useRef(fn);
  useEffect(() => {
    latest.current = fn;
  });
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | null = null;
    const start = () => {
      if (timer === null) timer = setInterval(() => latest.current(), Math.max(1, intervalSeconds) * 1000);
    };
    const stop = () => {
      if (timer !== null) {
        clearInterval(timer);
        timer = null;
      }
    };
    const onVisibility = () => {
      if (document.hidden) {
        stop();
      } else {
        latest.current();
        start();
      }
    };
    if (!document.hidden) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      stop();
    };
  }, [intervalSeconds]);
}
