/** OWNER: visible native coin symbol. Never use for API, payment calculations, or network IDs. */
export function displayCoinSymbol(value: string | null | undefined): string {
  return value === "TON" ? "GRAM" : (value ?? "");
}
