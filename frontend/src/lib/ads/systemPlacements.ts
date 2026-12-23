/**
 * Historical system ADS placement identifier.
 * Retained only to exclude old system placement records from user earning tasks.
 * Withdrawal does not require or request an ad; do not reintroduce this gate.
 */
export const WITHDRAW_REQUIRED_AD_PLACEMENT_CODE = "withdraw_required_ad" as const;

export function isSystemAdPlacementCode(code: string): boolean {
  return code === WITHDRAW_REQUIRED_AD_PLACEMENT_CODE;
}
