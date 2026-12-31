/** Display only; transport and calculations retain exact atomic precision. */
export function formatEconomyAmount(value: string): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return value;
  const [, sign, digits, fraction = ""] = match;
  const whole = digits.replace(/^0+(?=\d)/, "");
  const prefix = sign ? "−" : "";
  if (whole !== "0") return prefix + whole;
  if (!/[1-9]/.test(fraction)) return "0";
  const cents = fraction.padEnd(2, "0").slice(0, 2);
  return cents === "00" ? prefix + "<0.01" : prefix + "0." + cents;
}
