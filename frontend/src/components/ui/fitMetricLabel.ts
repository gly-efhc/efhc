// Observe captions only. Live balances, energy ticks and countdowns are siblings.
const captions = new Map<HTMLElement, number>();
let observer: ResizeObserver | undefined;
let frame = 0;

function scheduleFit() {
  if (!frame) frame = requestAnimationFrame(fit);
}

function fit() {
  frame = 0;
  const labels = Array.from(captions.keys());
  // Batch writes and reads across the entire grid, including the portfolio list.
  for (const label of labels) {
    label.dataset.metricFit = "normal";
    label.style.removeProperty("font-size");
  }
  const range = document.createRange();
  const sizes = labels.map(label => {
    range.selectNodeContents(label);
    const width = label.getBoundingClientRect().width;
    const text = range.getBoundingClientRect().width;
    if (!width || text <= width) return null;
    const scale = (width - 0.5) / text;
    return { label, scale, size: parseFloat(getComputedStyle(label).fontSize) };
  });
  for (const item of sizes) {
    if (!item) continue;
    const { label, scale, size } = item;
    label.style.fontSize = Math.max(.9, scale) * size + "px";
    // Prefer a wider cell to shrinking below 90% of the theme's type size.
    if (scale < .9) label.dataset.metricFit = "wide";
  }
  // A long value can still leave too little room alongside the caption.
  const fullRows = labels.filter(label => {
    if (label.dataset.metricFit !== "wide") return false;
    range.selectNodeContents(label);
    return range.getBoundingClientRect().width > label.getBoundingClientRect().width;
  });
  for (const label of fullRows) label.dataset.metricFit = "full";
  for (const label of labels) captions.set(label, label.offsetWidth);
}

/** React 19 callback ref. Release shared observers with the last visible card. */
export function fitMetricLabel(label: HTMLElement | null) {
  if (!label || !label.closest('[data-interface-app-mode="user"]')) return;
  if (!captions.size) {
    window.addEventListener("resize", scheduleFit);
    document.fonts?.addEventListener("loadingdone", scheduleFit);
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(entries => {
        for (const { target } of entries) {
          const node = target as HTMLElement;
          if (captions.has(node) && captions.get(node) !== node.offsetWidth) scheduleFit();
        }
      });
    }
  }
  captions.set(label, 0);
  observer?.observe(label);
  const textChanges = new MutationObserver(scheduleFit);
  textChanges.observe(label, { childList: true, characterData: true, subtree: true });
  scheduleFit();
  return () => {
    textChanges.disconnect();
    observer?.unobserve(label);
    captions.delete(label);
    if (!captions.size) {
      observer?.disconnect();
      observer = undefined;
      window.removeEventListener("resize", scheduleFit);
      document.fonts?.removeEventListener("loadingdone", scheduleFit);
      cancelAnimationFrame(frame);
      frame = 0;
    }
  };
}
