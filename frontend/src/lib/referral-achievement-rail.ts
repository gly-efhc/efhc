/** The track starts at the row's left edge and ends at the fifth circle (90%). */
export function referralAchievementFill(level: number, progress: number): number {
  const attained = Number.isFinite(level) ? Math.max(0, Math.min(5, Math.trunc(level))) : 0;
  const fraction = Number.isFinite(progress) ? Math.max(0, Math.min(1, progress)) : 0;
  const rowPosition = attained === 0 ? 10 * fraction : 10 + 20 * (attained - 1 + (attained === 5 ? 0 : fraction));
  return (rowPosition / 90) * 100;
}
