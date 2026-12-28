/**
 * Presentation-only preferences. The authenticated administrator's Global ID
 * namespaces the browser storage; it is not an authorization credential.
 */
type DisplayPage = "bank" | "bonuses";
type PreferenceStorage = Pick<Storage, "getItem" | "setItem">;

export function adminDisplayCheckboxKey(owner: string | null, page: DisplayPage): string | null {
  if (!owner || !/^\d{10}$/.test(owner) || owner === "0000000000") return null;
  if (page !== "bank" && page !== "bonuses") return null;
  return `efhc:admin:display-checkboxes:v1:${owner}:${page}`;
}

function validatedChoices<K extends string>(raw: unknown, defaults: Record<K, boolean>): Record<K, boolean> {
  const values = { ...defaults };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return values;
  const input = raw as Record<string, unknown>;
  for (const key of Object.keys(defaults) as K[]) {
    const value = input[key];
    if (Object.prototype.hasOwnProperty.call(input, key) && typeof value === "boolean") {
      values[key] = value;
    }
  }
  return values;
}

export function readAdminDisplayCheckboxes<K extends string>(
  storage: PreferenceStorage | null, key: string | null, defaults: Record<K, boolean>,
): Record<K, boolean> {
  if (!storage || !key) return { ...defaults };
  try {
    return validatedChoices(JSON.parse(storage.getItem(key) ?? "null"), defaults);
  } catch {
    return { ...defaults };
  }
}

export function writeAdminDisplayCheckboxes<K extends string>(
  storage: PreferenceStorage | null, key: string | null,
  defaults: Record<K, boolean>, values: Record<K, boolean>,
): void {
  if (!storage || !key) return;
  try {
    storage.setItem(key, JSON.stringify(validatedChoices(values, defaults)));
  } catch {
    // Browser storage may be unavailable; the current screen still works.
  }
}
