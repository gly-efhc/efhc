/** Full-width, five equally spaced circles at 10%, 30%, 50%, 70%, and 90%.
 * Fill each preceding segment by its true within-level fraction; the final
 * right-hand cap fills only when the fifth level is attained.
 */
export function referralAchievementFill(level: number, progress: number): number {
  const attained = Number.isFinite(level) ? Math.max(0, Math.min(5, Math.trunc(level))) : 0;
  const fraction = Number.isFinite(progress) ? Math.max(0, Math.min(1, progress)) : 0;
  if (attained === 5) return 100;
  return attained === 0 ? 10 * fraction : 10 + 20 * (attained - 1 + fraction);
}
