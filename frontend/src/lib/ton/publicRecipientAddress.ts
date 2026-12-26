import { Address } from "@ton/core/dist/address/Address";
import { GENESIS_WALLET_CHAIN, TON_TESTNET_CHAIN } from "./testnet-guard";

/** Public presentation for a TON recipient. Never substitute another account
 * or change the raw identity used for API, authorization or settlement. */
export function publicRecipientAddress(address: string): string | null {
  const value = address.trim();
  const testOnly = GENESIS_WALLET_CHAIN === TON_TESTNET_CHAIN;
  if (!value) return null;

  try {
    // A raw string is accepted only with a complete, exact account identity.
    // Friendly inputs must pass TON's format and checksum validation.
    const parsed = /^-?\d+:[0-9a-f]{64}$/i.test(value)
      ? Address.parseRaw(value)
      : (() => {
          const friendly = Address.parseFriendly(value);
          if (friendly.isTestOnly && !testOnly) return null;
          return friendly.address;
        })();
    if (!parsed) return null;
    const formatted = parsed.toString({ bounceable: false, urlSafe: true, testOnly });
    const check = Address.parseFriendly(formatted);
    if (check.isBounceable || check.isTestOnly !== testOnly || !check.address.equals(parsed)) {
      return null;
    }
    return formatted;
  } catch {
    return null;
  }
}
