import { useEffect, useRef } from "react";
import { TonConnect } from "@tonconnect/sdk";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../../demo/session";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../auth-session";
import { getProfileWallets, type WalletsMeOut } from "../../services/profile.service";
import { useNativeWalletBootstrap } from "./nativeWalletBootstrapContext";
import {
  authorizeNativeWalletLaunch, createNativeWalletRegistry, durableWalletLaunch, verifiedNativeWalletAddresses, writeNativeWalletLaunch,
} from "./nativeWalletSessionLaunch";

/**
 * Only an explicit persisted native slot selection defers the UI constructor.
 * The authenticated server identity and current bindings decide storage,
 * never the sessionStorage hint. All ordinary pre-auth and operator startup
 * takes the existing default provider path.
 */
export function NativeWalletBootstrapBridge({ manifestUrl }: { manifestUrl: string }) {
  const auth = useAuthSessionController();
  const bootstrap = useNativeWalletBootstrap();
  const revision = getAuthSessionRevision();
  const owner = auth.status === "authenticated" ? auth.context?.global_id ?? "" : "";
  const latest = useRef({ owner, revision, status: auth.status });
  latest.current = { owner, revision, status: auth.status };

  useEffect(() => {
    const hint = bootstrap.request;
    if (bootstrap.shopEnabled) return; // signed Shop authority arrives from the page scope API
    if (bootstrap.ready?.connector) {
      // A changed fully settled native identity cannot inherit the live
      // connector of another Global ID. Only the document is re-entered.
      if ((auth.status === "authenticated" && owner !== bootstrap.ready.launch.owner)
        || auth.status === "anonymous") window.location.reload();
      return;
    }
    if (!hint || bootstrap.ready) return;
    if (auth.status === "restoring" || auth.status === "authenticating") return;
    if (!owner || isDemoGuestSession()) {
      bootstrap.resolve(null);
      return;
    }
    const authorization = getAuthAuthorizationHeader();
    if (!authorization) { bootstrap.resolve(null); return; }
    const scope = { globalId: owner, revision: String(revision) };
    const controller = new AbortController();
    const stillCurrent = () => {
      const current = latest.current;
      return current.owner === owner && current.status === "authenticated"
        && Boolean(getAuthAuthorizationHeader());
    };
    void getProfileWallets<WalletsMeOut>(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (!stillCurrent() || getAuthSessionRevision() !== revision
        || getAuthAuthorizationHeader() !== authorization) { bootstrap.resolve(null); return; }
      const addresses = verifiedNativeWalletAddresses(result.wallets);
      const options = {
        scope, currentScope: () => stillCurrent() ? scope : null,
        local: window.localStorage, bindings: addresses,
      };
      const requested = hint !== "discover" && hint.owner === owner && !hint.shopRevision ? hint : null;
      // Recency is a restore candidate, never a claim of availability.
      const request = requested || durableWalletLaunch(options);
      if (!request) { bootstrap.resolve(null); return; }
      const storage = authorizeNativeWalletLaunch(request, options);
      if (storage === null) { bootstrap.resolve(null); return; }
      const connector = storage === undefined ? null : new TonConnect({
        manifestUrl, storage,
      });
      bootstrap.resolve({
        kind: "native", launch: request, connector, stillCurrent,
        async recordObserved(observed) {
          if (!stillCurrent() || observed.slotId !== request.slotId
            || (request.address !== null && request.address !== observed.address)) return false;
          const sameWallet = () => !connector || (connector.connected
            && connector.account?.address === observed.address
            && connector.account?.chain === "-239");
          if (!sameWallet()) return false;
          const proofRevision = getAuthSessionRevision();
          const proofAuthorization = getAuthAuthorizationHeader();
          try {
            const fresh = await getProfileWallets<WalletsMeOut>();
            if (!stillCurrent() || !sameWallet() || getAuthSessionRevision() !== proofRevision
              || getAuthAuthorizationHeader() !== proofAuthorization) return false;
            const verified = verifiedNativeWalletAddresses(fresh.wallets);
            if (!verified.has(observed.address)) return false;
            addresses.clear();
            for (const address of verified) addresses.add(address);
            const registry = createNativeWalletRegistry({ ...options, currentScope: () =>
              stillCurrent() && sameWallet() && getAuthSessionRevision() === proofRevision
                && getAuthAuthorizationHeader() === proofAuthorization ? scope : null,
            });
            await registry.recordVerified(observed);
            if (!stillCurrent() || !sameWallet()) return false;
            await registry.select(observed);
            if (!stillCurrent() || !sameWallet()) return false;
            writeNativeWalletLaunch(window.sessionStorage, {
              owner, slotId: request.slotId, address: observed.address, mode: "active",
            });
            return true;
          } catch { return false; }
        },
      });
    }).catch(() => {
      if (!controller.signal.aborted) bootstrap.resolve(null);
    });
    return () => controller.abort();
  }, [auth.status, owner, revision, manifestUrl, bootstrap.request, bootstrap.ready, bootstrap.resolve, bootstrap.shopEnabled]);

  return null;
}
