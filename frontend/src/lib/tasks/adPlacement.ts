// Placement is no longer an editable field. Existing values are retained exactly
// on edit; a newly created task inherits its chosen provider's default block.
export function retainExistingPlacement(ads: Record<string, unknown> | null): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  if (!ads) return result;
  for (const key of ["placement", "provider_placement"]) {
    if (Object.prototype.hasOwnProperty.call(ads, key)) result[key] = ads[key];
  }
  return result;
}
