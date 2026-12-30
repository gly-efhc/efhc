import { useEffect, useRef } from "react";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../../demo/session";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../auth-session";
import { getProfileWallets, type WalletsMeOut } from "../../services/profile.service";
import { useNativeWalletBootstrap } from "./nativeWalletBootstrapContext";
import { useWalletProvider } from "./WalletProvider";
import { adoptLegacyOfficialSession, observedLegacyWallet } from "./walletSessionAdoption";

/**
 * First bounded integration stage: record the already working native USER
 * legacy session after a fresh owner-scoped GET, without changing the SDK
 * provider bootstrap, login, connect, payment, or current wallet UI.
 */
export function NativeWalletSessionAdoption({ enabled }: { enabled: boolean }) {
  const auth = useAuthSessionController();
  const wallet = useWalletProvider();
  const bootstrap = useNativeWalletBootstrap();
  const revision = getAuthSessionRevision();
  const globalId = auth.status === "authenticated" ? auth.context?.global_id ?? "" : "";
  const eligible = Boolean(enabled && globalId && wallet.restoreSettled
    && wallet.activeAdapterId === "tonconnect" && !isDemoGuestSession());
  const legacy = eligible ? observedLegacyWallet(wallet.session?.raw) : null;
  const observed = legacy && bootstrap.ready ? { ...legacy, slotId: bootstrap.ready.launch.slotId } : legacy;
  const current = useRef({ eligible, globalId, revision, observed });
  current.current = { eligible, globalId, revision, observed };

  useEffect(() => {
    if (!eligible || !observed || typeof window === "undefined") return;
    if (bootstrap.ready) { void bootstrap.ready.recordObserved(observed); return; }
    const authorization = getAuthAuthorizationHeader();
    if (!authorization) return;
    const scope = { globalId, revision: String(revision) };
    const controller = new AbortController();
    const currentScope = () => {
      const live = current.current;
      return !controller.signal.aborted && live.eligible && live.globalId === globalId
        && live.revision === revision && getAuthSessionRevision() === revision
        && getAuthAuthorizationHeader() === authorization ? scope : null;
    };
    try {
      void adoptLegacyOfficialSession({
        scope,
        currentScope,
        currentObservation: () => current.current.observed,
        loadBindings: async () => {
          const result = await getProfileWallets<WalletsMeOut>(controller.signal);
          return result.wallets;
        },
        storage: window.localStorage,
      });
    } catch {
      // Unavailable browser persistence never blocks existing transport.
    }
    return () => controller.abort();
  // Follow only authoritative owner/session changes, not incidental renders.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eligible, globalId, revision, observed?.address, observed?.slotId, bootstrap.ready]);

  return null;
}
