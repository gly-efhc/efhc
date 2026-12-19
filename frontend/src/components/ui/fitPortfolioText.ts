// Fit this card's displayed text, without changing its grid, padding or values.
type Entry = { field: HTMLElement; sample: HTMLElement };
const entries = new Map<HTMLElement, Entry>();
const fields = new Map<HTMLElement, number>();
let observer: ResizeObserver | undefined;
let frame = 0;

function schedule() {
  if (!frame) frame = requestAnimationFrame(fit);
}

function fit() {
  frame = 0;
  const pending = [...entries];
  // Measure the theme's unmodified size in one batched read, then apply changes.
  for (const [node] of pending) node.style.removeProperty("font-size");
  const measured = pending.map(([node, { field, sample }]) => {
    const f = getComputedStyle(field);
    const available = field.clientWidth - parseFloat(f.paddingLeft) - parseFloat(f.paddingRight);
    const size = parseFloat(getComputedStyle(node).fontSize);
    const dot = node.classList.contains("efhc-panel-countdown-live") ? getComputedStyle(node, "::before") : null;
    const fixed = dot ? (parseFloat(dot.width) || 0) + (parseFloat(dot.marginLeft) || 0) + (parseFloat(dot.marginRight) || 0) : 0;
    const text = sample.getBoundingClientRect().width;
    if (!Number.isFinite(size) || available <= fixed || !text || text + fixed <= available) return null;
    return { node, next: size * (available - fixed - 1) / text };
  });
  for (const item of measured) if (item && item.next > 0) item.node.style.fontSize = item.next + "px";
}

/** Measure the steady probe for live values, never their rapidly changing text. */
export function fitPortfolioText(node: HTMLElement | null) {
  const field = node?.parentElement;
  const sample = node?.querySelector<HTMLElement>("[data-portfolio-fit-sample]") ??
    node?.querySelector<HTMLElement>("[data-portfolio-fit-text]");
  if (!node || !field || !sample) return;
  if (!entries.size) {
    if (typeof ResizeObserver !== "undefined") observer = new ResizeObserver(changes => {
      let resized = false;
      for (const { target } of changes) {
        const field = target as HTMLElement;
        if (!fields.has(field) || fields.get(field) === field.clientWidth) continue;
        fields.set(field, field.clientWidth);
        resized = true;
      }
      if (resized) schedule();
    });
    window.addEventListener("resize", schedule);
    document.fonts?.addEventListener("loadingdone", schedule);
  }
  if (!fields.has(field)) {
    fields.set(field, field.clientWidth);
    observer?.observe(field);
  }
  entries.set(node, { field, sample });
  const textChanges = new MutationObserver(schedule);
  textChanges.observe(sample, { childList: true, characterData: true, subtree: true });
  schedule();
  return () => {
    textChanges.disconnect();
    entries.delete(node);
    if (![...entries.values()].some(entry => entry.field === field)) {
      fields.delete(field);
      observer?.unobserve(field);
    }
    if (!entries.size) {
      observer?.disconnect();
      observer = undefined;
      window.removeEventListener("resize", schedule);
      document.fonts?.removeEventListener("loadingdone", schedule);
      cancelAnimationFrame(frame);
      frame = 0;
    }
  };
}
