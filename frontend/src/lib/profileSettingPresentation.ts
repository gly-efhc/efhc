/** Display the positive Animation preference without changing the stored
 * legacy reduce_motion flag or any of the other setting semantics. */
export function profileSettingActive(key: string, storedValue: boolean): boolean {
  return key === "reduce_motion" ? !storedValue : storedValue;
}
