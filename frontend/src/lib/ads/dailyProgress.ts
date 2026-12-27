export function adDailyProgress(
  progress: Record<string, unknown> | null | undefined,
  utcDay: string,
): { remaining: number; limit: number; label: string } | null {
  if (!progress || progress.ad_utc_date !== utcDay) return null;
  const limit = progress.ad_daily_limit;
  const rewarded = progress.ad_daily_rewarded;
  if (typeof limit !== "number" || !Number.isSafeInteger(limit) || limit < 1 ||
      typeof rewarded !== "number" || !Number.isSafeInteger(rewarded) || rewarded < 0) return null;
  const remaining = Math.max(0, limit - rewarded);
  return { remaining, limit, label: `${String(remaining).padStart(String(limit).length, "0")}/${limit}` };
}
