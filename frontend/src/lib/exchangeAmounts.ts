export function readExchangeD8(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  const fixed = /^(\d+)(?:\.(\d{1,8}))?$/.exec(text);
  if (fixed) return fixed[1].replace(/^0+(?=\d)/,"") + "." + (fixed[2] || "").padEnd(8,"0");
  // Compatibility with Python Decimal str() for small exact D8 values.
  const scientific = /^(\d+)(?:\.(\d{1,8}))?[eE]-(\d{1,2})$/.exec(text);
  if (!scientific) return null;
  const exponent = Number(scientific[3]);
  const fraction = scientific[2] || "";
  if (exponent < 1 || exponent + fraction.length > 8) return null;
  const digits = scientific[1] + fraction;
  const cut = scientific[1].length - exponent;
  const whole = cut > 0 ? digits.slice(0,cut) : "0";
  const decimals = cut > 0 ? digits.slice(cut) : "0".repeat(-cut) + digits;
  return whole.replace(/^0+(?=\d)/,"") + "." + decimals.padEnd(8,"0");
}

export function validExchangeAmount(value: string): boolean { return /^\d+(?:\.\d{1,8})?$/.test(value); }

export function recoverExchangeDraft(value: string): string { return /^\d*(?:\.\d{0,8})?$/.test(value) ? value : ""; }
