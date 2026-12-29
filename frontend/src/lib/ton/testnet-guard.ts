/** Explicit browser wallet-chain boundary for EFHC.
 *
 * All EFHC wallet execution uses TON mainnet, including the internal TEST economy.
 * The retained Testnet constants identify rejected input only.
 * This does not change the internal TEST ledger, create signing keys,
 * transfer assets automatically, or weaken TON Proof verification.
 */
export const TON_TESTNET_CHAIN = "-3" as const;
export const TON_MAINNET_CHAIN = "-239" as const;
export const TON_TESTNET_JSON_RPC_ENDPOINT = "https://testnet.toncenter.com/api/v" + "2/jsonRPC";
export const TON_MAINNET_JSON_RPC_ENDPOINT = "https://toncenter.com/api/v" + "2/jsonRPC";

export const GENESIS_WALLET_CHAIN = TON_MAINNET_CHAIN;
export const GENESIS_JSON_RPC_ENDPOINT = TON_MAINNET_JSON_RPC_ENDPOINT;

export function requireGenesisWalletNetwork(chain: unknown): void {
  if (chain !== GENESIS_WALLET_CHAIN) {
    throw new Error("TON_MAINNET_WALLET_REQUIRED");
  }
}

export function requireGenesisTransactionNetwork(
  transactionNetwork: unknown,
  walletNetwork: unknown,
): void {
  requireGenesisWalletNetwork(walletNetwork);
  if (transactionNetwork !== GENESIS_WALLET_CHAIN) {
    throw new Error("TON_MAINNET_TRANSACTION_REQUIRED");
  }
}

export function requireGenesisJsonRpcEndpoint(endpoint: string): void {
  // Derive the sender Jetton wallet using the same actual chain.
  // Reject arbitrary endpoints and credential-bearing redirect URLs.
  const expected = GENESIS_JSON_RPC_ENDPOINT;
  if (endpoint !== expected) {
    throw new Error("TON_MAINNET_RPC_REQUIRED");
  }
}
