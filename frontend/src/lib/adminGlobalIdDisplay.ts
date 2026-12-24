import { formatGlobalId, isGlobalId } from "../types/identity";

/** Display only the canonical API owner value. Never infer an owner from a
 * provider identifier, entity label or numeric operation ID. */
export function adminGlobalIdValue(value: unknown): string {
  return isGlobalId(value) ? formatGlobalId(value) : "—";
}

export function adminGlobalIdCaption(value: unknown): string {
  return isGlobalId(value) ? `Global ID ${formatGlobalId(value)}` : "Global ID не определён";
}
