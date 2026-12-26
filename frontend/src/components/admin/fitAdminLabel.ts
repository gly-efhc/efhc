// Admin-only: preserve the existing slot and change only the font size.
export function fitAdminFontSize(width: number, text: number, normal: number): number | null {
  if (!(width > 0 && text > width && normal > 0)) return null;
  return Math.min(normal, Math.max(8, normal * Math.max(0, width - 0.5) / text));
}

type Label = { width: number; restore: () => void };
const labels = new Map<HTMLElement, Label>();
const MOBILE = "(max-width: 480px)";
let observer: ResizeObserver | undefined;
let pending = 0;

function schedule() {
  if (!pending) pending = requestAnimationFrame(fit);
}

// Exact Admin values and the four compact payout labels retain one line at every viewport.
function isHomeMetric(node: HTMLElement) {
  return node.matches(
    '.efhc-admin-shell[data-admin-page-marker="ADM-00"] [data-admin-business-summary="true"] .efhc-admin-stat-card .font-semibold.leading-none,' +
    '.efhc-admin-shell[data-admin-page-marker="ADM-00"] .efhc-admin-home-bank-charts article > strong,' +
    '.efhc-admin-user-profile .efhc-admin-history-balance-row > strong,' +
    '.efhc-admin-user-profile .efhc-admin-history-bank-operation-value > strong,' +
    '.efhc-admin-user-profile .efhc-admin-user-stat-grid > article > strong,' +
    '.efhc-admin-user-profile [data-admin-exact-amount="true"],' +
    '.efhc-admin-shell[data-admin-page-marker="ADM-02"] [data-admin-bank-exact-amount="true"],' +
    '.efhc-admin-shell[data-admin-page-marker="ADM-03"] [data-admin-withdraw-status-label="true"]'
  );
}

function fit() {
  pending = 0;
  // Measure at the stylesheet's unmodified font size, never from the last fit.
  const compact = window.matchMedia(MOBILE).matches;
  for (const [node, label] of labels) {
    label.restore();
    if (compact) node.style.setProperty("white-space", "nowrap", "important");
    else if (isHomeMetric(node)) node.style.setProperty("white-space", "nowrap", "important");
  }
  if (!compact) {
    for (const [node, label] of labels) label.width = node.clientWidth;
    if (!Array.from(labels.keys()).some(isHomeMetric)) return;
  }
  const range = document.createRange();
  const changes = Array.from(labels.keys()).filter(node => compact || isHomeMetric(node)).map(node => {
    const metrics = getComputedStyle(node);
    const width = node.clientWidth - (parseFloat(metrics.paddingLeft) || 0) - (parseFloat(metrics.paddingRight) || 0);
    range.selectNodeContents(node);
    const textWidth = range.getBoundingClientRect().width;
    const normal = parseFloat(metrics.fontSize);
    const strict = isHomeMetric(node);
    // Exact D8 text cannot be rounded, truncated or wrapped. Only font size adjusts.
    const next = strict && width > 1 && textWidth > width && normal > 0
      ? normal * (width - 0.75) / textWidth
      : fitAdminFontSize(width, textWidth, normal);
    const wrap = !strict && next !== null && textWidth * next / normal > width;
    return [node, next, wrap] as const;
  });
  for (const [node, next, wrap] of changes) {
    if (next !== null) node.style.setProperty("font-size", next + "px", "important");
    // Keep the complete value visible when even the minimum font cannot fit.
    if (wrap) {
      node.style.setProperty("white-space", "normal", "important");
      node.style.setProperty("overflow-wrap", "anywhere", "important");
    }
    const label = labels.get(node);
    if (label) label.width = node.clientWidth;
  }
}

export function fitAdminLabel(node: HTMLElement | null) {
  if (!node?.closest('[data-interface-app-mode="admin"]')) return;
  if (!labels.size) {
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(entries => {
        if (entries.some(({target}) => labels.get(target as HTMLElement)?.width !== target.clientWidth)) schedule();
      });
    }
    window.addEventListener("resize", schedule);
    document.fonts?.addEventListener("loadingdone", schedule);
  }
  const whiteSpace = node.style.getPropertyValue("white-space");
  const whiteSpacePriority = node.style.getPropertyPriority("white-space");
  const overflowWrap = node.style.getPropertyValue("overflow-wrap");
  const overflowWrapPriority = node.style.getPropertyPriority("overflow-wrap");
  const fontSize = node.style.getPropertyValue("font-size");
  const fontSizePriority = node.style.getPropertyPriority("font-size");
  const restore = () => {
    node.style.setProperty("white-space", whiteSpace, whiteSpacePriority);
    node.style.setProperty("font-size", fontSize, fontSizePriority);
    node.style.setProperty("overflow-wrap", overflowWrap, overflowWrapPriority);
  };
  labels.set(node, { width: node.clientWidth, restore });
  observer?.observe(node);
  const text = new MutationObserver(schedule);
  text.observe(node, {childList: true, characterData: true, subtree: true});
  schedule();
  return () => {
    text.disconnect();
    observer?.unobserve(node);
    labels.delete(node);
    restore();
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
