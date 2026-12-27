/** Reconcile to the confirmed value immediately, including downward corrections.
 * This is display state, never a ledger write. */
export function reconcileEnergyAnchor(_previous: {base_scaled: bigint; base_client_ms: number}, confirmed: bigint, now: number) {
  return {base_scaled: confirmed < 0n ? 0n : confirmed, base_client_ms: now};
}

/** Maximum display-only projection until the next known panel expiry.
 * This never affects lifetime accounting, ledger or server-authoritative UTC.
 * An unavailable/invalid expiry is handled conservatively; absent expiry means
 * no known cutoff, and server-side verification still decides all balances. */
export function energyDisplayProjectionWindowMs(serverNowIso: string | null, nearestExpiryIso: string | null): number {
  if (!nearestExpiryIso) return Infinity;
  if (!serverNowIso) return 0;
  const start = Date.parse(serverNowIso);
  const expiry = Date.parse(nearestExpiryIso);
  if (!Number.isFinite(start) || !Number.isFinite(expiry)) return 0;
  return Math.max(0, expiry - start);
}


/** Elapsed wall time since the server's authoritative snapshot boundary.
 * Query updatedAt survives offline reload; it guards against a device clock
 * that was already skewed when the snapshot was received. These values are
 * display estimates only: the backend alone commits generated energy. */
export function energyElapsedSinceSnapshotMs(
  serverNowIso: string | null,
  snapshotUpdatedAtMs: number | null | undefined,
  clientNowMs: number,
): number {
  if (!serverNowIso || !Number.isFinite(clientNowMs)) return 0;
  const serverNowMs = Date.parse(serverNowIso);
  if (!Number.isFinite(serverNowMs)) return 0;
  const updatedAtValid = snapshotUpdatedAtMs != null
    && Number.isFinite(snapshotUpdatedAtMs) && snapshotUpdatedAtMs > 0;
  const clientReceivedAtMs = updatedAtValid ? snapshotUpdatedAtMs : serverNowMs;
  // When the client's clock and server clock do not agree, measure elapsed
  // time from the cached receipt instead of generating imaginary past hours.
  // Even a small future server stamp must not freeze the local display until
  // the client wall clock catches up. The verified snapshot receipt is the
  // local anchor in that case; preserve the existing large-skew guard.
  const anchorMs = updatedAtValid && (clientReceivedAtMs < serverNowMs || Math.abs(clientReceivedAtMs - serverNowMs) > 10_000)
    ? clientReceivedAtMs
    : serverNowMs;
  return Math.max(0, Math.floor(clientNowMs - anchorMs));
}

/** One exact D8 display projection for both cached startup and live ticks.
 * Rate is the aggregate kWh/sec confirmed by the backend, scaled to D8.
 * Never changes server totals, a user's exchange entitlement or ledger. */
export function projectEnergyD8(
  confirmedScaled: bigint,
  aggregateRateScaled: bigint,
  elapsedMs: number,
): bigint {
  const base = confirmedScaled < 0n ? 0n : confirmedScaled;
  if (aggregateRateScaled <= 0n || !Number.isFinite(elapsedMs) || elapsedMs <= 0) return base;
  const wholeMs = Math.floor(elapsedMs);
  if (!Number.isSafeInteger(wholeMs)) return base;
  return base + (aggregateRateScaled * BigInt(wholeMs)) / 1000n;
}

export type PanelContinuation = {panel_id: string; generated_kwh: string; remainder: number; expires_at_us: string; vip_from_us?: string | null};
export type GenerationContinuation = {as_of_us: string; active_panels: PanelContinuation[]; exchanged_kwh_total: string; baseRateD8?: bigint; vipRateD8?: bigint};
export function exactD8(value: string): bigint {
  return BigInt(value.replace(".", ""));
}
/** One truncation per panel, including a known expiry-driven VIP promotion.
 * An older cached server payload has no vip_from_us and keeps its original
 * uniform estimate. The new schedule is authoritative only for its snapshot.
 */
export function panelDeltaD8(
  panel: PanelContinuation, boundary: bigint, elapsedUs: bigint, rate: bigint,
  baseRate = rate, vipRate = rate,
): bigint {
  const remaining = BigInt(panel.expires_at_us) - boundary;
  const duration = elapsedUs < remaining ? elapsedUs : remaining;
  if (duration <= 0n) return 0n;
  if (panel.vip_from_us === undefined) {
    return rate <= 0n ? 0n : (BigInt(panel.remainder) + duration * rate) / 1000000n;
  }
  if (baseRate < 0n || vipRate < baseRate) return 0n;
  const vipStart = panel.vip_from_us === null ? boundary + duration : BigInt(panel.vip_from_us);
  const clippedStart = vipStart < boundary ? boundary : vipStart;
  const vipUs = boundary + duration > clippedStart ? boundary + duration - clippedStart : 0n;
  return (BigInt(panel.remainder) + duration * baseRate + vipUs * (vipRate - baseRate)) / 1000000n;
}
export function continuationElapsedUs(boundary: string, receiptMs: number | null | undefined, nowMs: number): bigint {
  if (!Number.isFinite(nowMs) || nowMs <= 0) return 0n;
  const start = BigInt(boundary);
  const received = receiptMs && Number.isSafeInteger(receiptMs) ? BigInt(receiptMs) * 1000n : start;
  const skew = received - start;
  // A future server boundary is mapped to the time it was received locally.
  const anchor = skew > 10000000n || skew < 0n ? received : start;
  const elapsed = BigInt(Math.floor(nowMs)) * 1000n - anchor;
  return elapsed > 0n ? elapsed : 0n;
}
export function projectContinuationD8(
  confirmed: bigint, continuation: GenerationContinuation, elapsedUs: bigint, rate: bigint,
  baseRate = continuation.baseRateD8 ?? rate, vipRate = continuation.vipRateD8 ?? rate,
): bigint {
  const boundary = BigInt(continuation.as_of_us);
  return continuation.active_panels.reduce((total, panel) =>
    total + panelDeltaD8(panel, boundary, elapsedUs, rate, baseRate, vipRate), confirmed);
}

export function projectContinuationRateD8(
  continuation: GenerationContinuation, elapsedUs: bigint, rate: bigint,
  baseRate = continuation.baseRateD8 ?? rate, vipRate = continuation.vipRateD8 ?? rate,
): bigint {
  const now = BigInt(continuation.as_of_us) + (elapsedUs > 0n ? elapsedUs : 0n);
  return continuation.active_panels.reduce((total, panel) => {
    if (BigInt(panel.expires_at_us) <= now) return total;
    if (panel.vip_from_us === undefined) return total + rate;
    return total + (panel.vip_from_us !== null && BigInt(panel.vip_from_us) <= now
      ? vipRate : baseRate);
  }, 0n);
}

/** Confirmed groups at the snapshot boundary, or original uniform cached status. */
export function generationBreakdownD8(
  activeCount: number, isVip: boolean, baseRate: bigint, vipRate: bigint,
  continuation?: GenerationContinuation | null,
) {
  const vipCount = continuation && continuation.active_panels.every(p => p.vip_from_us !== undefined)
    ? continuation.active_panels.filter(p => p.vip_from_us != null &&
      BigInt(p.vip_from_us) <= BigInt(continuation.as_of_us)).length
    : isVip ? activeCount : 0;
  const baseCount = activeCount - vipCount;
  if (baseCount < 0) return [];
  return [
    {tier: "VIP", count: vipCount, subtotal: vipRate * BigInt(vipCount)},
    {tier: "BASE", count: baseCount, subtotal: baseRate * BigInt(baseCount)},
  ].filter(row => row.count > 0 || (activeCount === 0 && row.tier === (isVip ? "VIP" : "BASE")));
}

/** Presentation only: before VIP the existing one-panel rate stays unchanged.
 * The approved VIP display expands only non-zero groups; all group ownership
 * and subtotals are calculated by the original snapshot allocation above. */
export function panelGenerationViewD8(
  activeCount: number, isVip: boolean, baseRate: bigint, vipRate: bigint,
  continuation?: GenerationContinuation | null,
) {
  const groups = isVip && activeCount > 0
    ? generationBreakdownD8(activeCount, isVip, baseRate, vipRate, continuation)
      .filter(row => row.count > 0)
      .reverse()
      .map(row => ({ ...row, perPanel: row.tier === "VIP" ? vipRate : baseRate }))
    : [];
  return { singleRate: isVip ? vipRate : baseRate, groups };
}
