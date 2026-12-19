import { useEffect, useState } from "react";

const listeners = new Set<(now: number) => void>();
let timer: ReturnType<typeof setInterval> | undefined;
let originWall = 0;
let originMono = 0;
function publish() {
  const now = originWall + Math.max(0, performance.now() - originMono);
  listeners.forEach(listener => listener(now));
}
function reconcile() {
  if (timer !== undefined) clearInterval(timer);
  timer = undefined;
  if (!listeners.size || document.hidden) return;
  publish();
  timer = setInterval(publish, 333);
}
export function useVisualClock(enabled: boolean): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    if (!listeners.size) {
      originWall = Date.now();
      originMono = performance.now();
      document.addEventListener("visibilitychange", reconcile);
    }
    listeners.add(setNow);
    reconcile();
    return () => {
      listeners.delete(setNow);
      if (!listeners.size) {
        if (timer !== undefined) clearInterval(timer);
        timer = undefined;
        document.removeEventListener("visibilitychange", reconcile);
      }
    };
  }, [enabled]);
  return enabled ? now : 0;
}
