// Admin-only: preserve the existing slot and change only the font size.
export function fitAdminFontSize(width: number, text: number, normal: number): number | null {
  if (!(width > 0 && text > width && normal > 0)) return null;
  return Math.max(8, normal * (width - 0.5) / text);
}

const labels = new Map<HTMLElement, number>();
let observer: ResizeObserver | undefined;
let pending = 0;

function schedule() {
  if (!pending) pending = requestAnimationFrame(fit);
}

function fit() {
  pending = 0;
  // Measure at the stylesheet's unmodified font size, never from the last fit.
  for (const node of labels.keys()) node.style.removeProperty("font-size");
  const range = document.createRange();
  const changes = Array.from(labels.keys(), node => {
    const metrics = getComputedStyle(node);
    const width = node.clientWidth - (parseFloat(metrics.paddingLeft) || 0) - (parseFloat(metrics.paddingRight) || 0);
    range.selectNodeContents(node);
    return [node, fitAdminFontSize(width, range.getBoundingClientRect().width, parseFloat(metrics.fontSize))] as const;
  });
  for (const [node, next] of changes) {
    if (next !== null) node.style.setProperty("font-size", next + "px", "important");
    labels.set(node, node.clientWidth);
  }
}

export function fitAdminLabel(node: HTMLElement | null) {
  if (!node?.closest('[data-interface-app-mode="admin"]')) return;
  if (!labels.size) {
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(entries => {
        if (entries.some(({target}) => labels.get(target as HTMLElement) !== target.clientWidth)) schedule();
      });
    }
    window.addEventListener("resize", schedule);
    document.fonts?.addEventListener("loadingdone", schedule);
  }
  const whiteSpace = node.style.getPropertyValue("white-space");
  const whiteSpacePriority = node.style.getPropertyPriority("white-space");
  const fontSize = node.style.getPropertyValue("font-size");
  const fontSizePriority = node.style.getPropertyPriority("font-size");
  node.style.setProperty("white-space", "nowrap", "important");
  labels.set(node, node.clientWidth);
  observer?.observe(node);
  const text = new MutationObserver(schedule);
  text.observe(node, {childList: true, characterData: true, subtree: true});
  schedule();
  return () => {
    text.disconnect();
    observer?.unobserve(node);
    labels.delete(node);
    node.style.setProperty("white-space", whiteSpace, whiteSpacePriority);
    node.style.setProperty("font-size", fontSize, fontSizePriority);
    if (!labels.size) {
      observer?.disconnect();
      observer = undefined;
      window.removeEventListener("resize", schedule);
      document.fonts?.removeEventListener("loadingdone", schedule);
      cancelAnimationFrame(pending);
      pending = 0;
    }
  };
}
