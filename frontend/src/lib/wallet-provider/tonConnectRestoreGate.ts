/**
 * The official SDK may finish its initial wait before a retained HTTP
 * connection has completed. Never treat that as permission to replace it.
 * Inspect only presence, never persist, expose or log the SDK session ID.
 */
export async function canSettleTonConnectRestore(sdk: {
  isConnected: () => boolean;
  getSessionId: () => Promise<string | null>;
}): Promise<boolean> {
  if (sdk.isConnected()) return true;
  try {
    const retained = Boolean(await sdk.getSessionId());
    // The wallet may have restored while the SDK was reading its storage.
    return sdk.isConnected() || !retained;
  } catch {
    return sdk.isConnected();
  }
}
