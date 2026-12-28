import { useCallback, useEffect, useRef, useState } from "react";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import {
  adminDisplayCheckboxKey,
  readAdminDisplayCheckboxes,
  writeAdminDisplayCheckboxes,
} from "../../lib/adminDisplayCheckboxes";

function localPreferencesStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function useAdminDisplayCheckboxes<K extends string>(
  page: "bank" | "bonuses", defaults: Record<K, boolean>,
): readonly [Record<K, boolean>, (choice: K, checked: boolean) => void] {
  const auth = useAuthSessionController();
  const owner = auth.status === "authenticated" ? auth.context?.global_id ?? null : null;
  const key = adminDisplayCheckboxKey(owner, page);
  type Snapshot = { key: string | null; values: Record<K, boolean> };
  const [snapshot, setSnapshot] = useState<Snapshot>(() => ({ key: null, values: defaults }));
  const latest = useRef<Snapshot>(snapshot);

  useEffect(() => {
    const restored = { key, values: readAdminDisplayCheckboxes(localPreferencesStorage(), key, defaults) };
    latest.current = restored;
    setSnapshot(restored);
  }, [key, defaults]);

  const setChoice = useCallback((choice: K, checked: boolean) => {
    if (!key || !Object.prototype.hasOwnProperty.call(defaults, choice)) return;
    // If a click arrives before account restoration, start from saved choices,
    // not defaults or the previous administrator's values.
    const storage = localPreferencesStorage();
    const current = latest.current.key === key
      ? latest.current.values
      : readAdminDisplayCheckboxes(storage, key, defaults);
    const values = { ...current, [choice]: checked };
    const next = { key, values };
    latest.current = next;
    setSnapshot(next);
    // Only an explicit checkbox action writes, never initial hydration.
    writeAdminDisplayCheckboxes(storage, key, defaults, values);
  }, [key, defaults]);

  return [snapshot.key === key ? snapshot.values : defaults, setChoice] as const;
}
