// OWNER-approved English labels for the Energy page; locale and skin names do not affect them.
const ENERGY_LEVEL_NAMES = [
  "Energy Initiate",
  "Energy Creator",
  "Energy Pioneer",
  "Green Creator",
  "Energy Adept",
  "Energy Master",
  "Nature Keeper",
  "Planet Protector",
  "Energy Titan",
  "Grand Master",
  "Energy Architect",
  "Guardian of Humanity",
] as const;

export function energyLevelName(level: number): string {
  return ENERGY_LEVEL_NAMES[level - 1] ?? ENERGY_LEVEL_NAMES[0];
}

/** Exact D8 percentage of the current energy level. No demo presentation offsets. */
export function levelProgressPct(
  generatedKwhScaled: bigint,
  levelStartScaled: bigint | null,
  levelEndScaled: bigint | null,
  level: number,
): number {
  if (level >= 12) return 100;
  if (
    levelStartScaled === null ||
    levelEndScaled === null ||
    levelEndScaled <= levelStartScaled
  ) return 0;

  const span = levelEndScaled - levelStartScaled;
  const fromStart = generatedKwhScaled - levelStartScaled;
  const bounded = fromStart < 0n ? 0n : fromStart > span ? span : fromStart;
  return Number((bounded * 100n) / span);
}
