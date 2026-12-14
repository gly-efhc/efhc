/** Local interaction signal for UI state and protected session recovery only.
 * It never refreshes ordinary application queries. */
export function startActivitySync(target: EventTarget = window): () => void {
  let last = 0;
  const events = ["pointerdown", "pointermove", "touchstart", "keydown", "scroll", "focus", "visibilitychange", "online"];
  const sync = () => {
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    const now = Date.now();
    if (now - last < 1000) return;
    last = now;
    target.dispatchEvent(new Event("efhc:local-activity"));
  };
  for (const event of events) target.addEventListener(event, sync, {passive: true, capture: true});
  return () => {for (const event of events) target.removeEventListener(event, sync, {capture: true});};
}
