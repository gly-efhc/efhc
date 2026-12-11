import { Address } from "@ton/core";
import { TonClient } from "@ton/ton";
import { GENESIS_WALLET_CHAIN, requireGenesisJsonRpcEndpoint } from "./testnet-guard";
import { parseEfhcJettonD8 } from "./units";

type FundsArgs = {
  endpoint: string;
  ownerAddress: string;
  jettonMasterAddress: string;
  senderJettonWallet: string;
  amountEfhc: string;
  attachedGramNano: string;
};

function exactBalance(value: unknown): bigint {
  if (typeof value === "bigint" && value >= 0n) return value;
  if (typeof value === "string" && /^\d+$/.test(value)) return BigInt(value);
  if (typeof value === "number" && Number.isSafeInteger(value) && value >= 0) return BigInt(value);
  throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
}

async function tonApiRead(path: string, missingJetton = false): Promise<unknown> {
  if (GENESIS_WALLET_CHAIN !== "-239") throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch("https://tonapi.io/v" + "2/accounts/" + path, {
      method: "GET", headers: { accept: "application/json" }, signal: controller.signal,
    });
    if (missingJetton && response.status === 404) throw new Error("EFHC_JETTON_BALANCE_NOT_FOUND");
    if (!response.ok) throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
    return await response.json();
  } finally { clearTimeout(timer); }
}

export function assertKnownDirectDepositFunds(args: {
  jettonBalance: bigint; gramBalance: bigint; amountEfhc: string; attachedGramNano: string;
}): void {
  const required = parseEfhcJettonD8(args.amountEfhc);
  const attached = exactBalance(args.attachedGramNano);
  if (required <= 0n || attached <= 0n) throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
  if (args.jettonBalance < required) throw new Error("EFHC_JETTON_INSUFFICIENT_FUNDS");
  if (args.gramBalance < attached) throw new Error("GRAM_INSUFFICIENT_FUNDS");
}

/** Read-only preflight, exact integer comparison. The attached native value
 * is a lower bound, NOT a prediction of the final network charge. */
export async function assertDirectDepositFunds(args: FundsArgs): Promise<void> {
  requireGenesisJsonRpcEndpoint(args.endpoint);
  const owner = Address.parse(args.ownerAddress);
  const master = Address.parse(args.jettonMasterAddress);
  const senderWallet = Address.parse(args.senderJettonWallet);
  const client = new TonClient({ endpoint: args.endpoint, timeout: 8000 });
  const ownerPath = encodeURIComponent(owner.toRawString());
  const readJetton = async (): Promise<bigint> => {
    let data;
    try { data = await client.runMethod(senderWallet, "get_wallet_data"); }
    catch {
      const body = await tonApiRead(ownerPath + "/jettons/" + encodeURIComponent(master.toRawString()), true) as {
        balance?: unknown; jetton?: {address?: string}; wallet_address?: {address?: string};
      };
      if (!body?.jetton?.address || !body.wallet_address?.address
        || !Address.parse(body.jetton.address).equals(master)
        || !Address.parse(body.wallet_address.address).equals(senderWallet)) {
        throw new Error("EFHC_JETTON_MASTER_MISMATCH");
      }
      return exactBalance(body.balance);
    }
    const balance = exactBalance(data.stack.readBigNumber());
    if (!data.stack.readAddress().equals(owner) || !data.stack.readAddress().equals(master)) {
      throw new Error("EFHC_JETTON_MASTER_MISMATCH");
    }
    return balance;
  };
  const readGram = async (): Promise<bigint> => {
    try { return exactBalance(await client.getBalance(owner)); }
    catch {
      const body = await tonApiRead(ownerPath) as { address?: string; balance?: unknown };
      if (!body?.address || !Address.parse(body.address).equals(owner)) {
        throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
      }
      return exactBalance(body.balance);
    }
  };
  const [jetton, gram] = await Promise.allSettled([readJetton(), readGram()]);
  // A definite shortage in either asset remains useful even when the other
  // read is unavailable. No zero balance is fabricated from a failed read.
  if (jetton.status === "rejected" && jetton.reason instanceof Error
      && ["EFHC_JETTON_MASTER_MISMATCH", "EFHC_JETTON_BALANCE_NOT_FOUND"].includes(jetton.reason.message)) throw jetton.reason;
  if (jetton.status === "fulfilled" && jetton.value < parseEfhcJettonD8(args.amountEfhc)) {
    throw new Error("EFHC_JETTON_INSUFFICIENT_FUNDS");
  }
  if (gram.status === "fulfilled" && gram.value < exactBalance(args.attachedGramNano)) {
    throw new Error("GRAM_INSUFFICIENT_FUNDS");
  }
  if (jetton.status !== "fulfilled" || gram.status !== "fulfilled") {
    throw new Error("DIRECT_DEPOSIT_BALANCE_UNAVAILABLE");
  }
  assertKnownDirectDepositFunds({
    jettonBalance: jetton.value, gramBalance: gram.value,
    amountEfhc: args.amountEfhc, attachedGramNano: args.attachedGramNano,
  });
}
