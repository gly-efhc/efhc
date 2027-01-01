import React, {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  clearAuthSession,
  getAuthAuthorizationHeader,
  readAuthSession,
  subscribeAuthSessionInvalidation,
  type AuthSessionContext,
} from "../lib/auth-session";
import {
  fetchAuthSessionContext,
  revokeAuthSession,
  type AuthSessionExpectation,
} from "../lib/auth-session-client";
import { completeTelegramSessionLogin } from "../lib/telegram-auth";
import { ApiError } from "../lib/api";
import { getTelegramInitData, getTelegramUser } from "../lib/telegram";
import { completeTonProofLogin } from "../lib/ton-auth";
import { noteTutorialRegistration, noteTutorialFirstEntry } from "../features/tutorial/registration-bridge";
import {
  captureReferralStartParamFromFirstEntry,
  consumeReferralStartParamForRestoredSession,
} from "../lib/referral-start-param";
import {beginDisplayOwnerResolution,forgetResolvedDisplayOwner,resolvedDisplayOwner,subscribeDisplayOwner} from "../lib/displayOwner";
import {forgetSignedOutUser} from "../lib/queryClient";
import {restoreTelegramDeviceCache} from "../lib/userDataCache";
import { clearDemoSession, currentDemoSessionScope, isDemoBackendMode, loginDemoGuest as issueDemoGuest, loginDemo as issueDemoLogin, loginDemoVisual as issueDemoVisual, selectDemoGlobalId as issueDemoSelection, logoutDemo as revokeDemoLogin } from "../demo/session";

export type AuthBootstrapStatus =
  | "anonymous"
  | "restoring"
  | "authenticated"
  | "authenticating"
  | "error";

export type ProviderState = Readonly<{
  provider: string | null;
  authenticated: boolean;
}>;

export type AuthState = Readonly<{
  status: AuthBootstrapStatus;
  context: AuthSessionContext | null;
  errorCode: string | null;
}>;

type AuthSessionController = AuthState & {
  restoreSession: () => Promise<AuthSessionContext | null>;
  logout: () => Promise<void>;
  loginTelegram: (username?: string) => Promise<AuthSessionContext>;
  loginTon: (proofRequest: unknown, username?: string) => Promise<AuthSessionContext>;
  loginDemo: (password: string) => Promise<AuthSessionContext>;
  loginDemoVisual: (key: string) => Promise<AuthSessionContext>;
  selectDemoGlobalId: (globalId: string) => Promise<AuthSessionContext>;
};

const AuthSessionStore =
  createContext<AuthSessionController | null>(null);

function initialAuthState(): AuthState {
  return getTelegramInitData() || readAuthSession() || isDemoBackendMode()
    ? { status: "restoring", context: null, errorCode: null }
    : { status: "anonymous", context: null, errorCode: null };
}

function errorCode(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    const body = error.payload as { detail?: { details?: { reason?: unknown } } } | null;
    if (body?.detail?.details?.reason === "USERNAME_REQUIRED") return "USERNAME_REQUIRED";
  }
  if (error instanceof Error && error.message) return error.message;
  return "AUTH_SESSION_BOOTSTRAP_FAILED";
}

export function AuthSessionProvider(props: {
  children: ReactNode;
}): React.JSX.Element {
  const [state, setState] = useState<AuthState>(initialAuthState);
  const queryClient = useQueryClient();
  const telegramBootstrapStarted = useRef(false);
  const telegramLoginFlight = useRef<Promise<AuthSessionContext> | null>(null);
  const guestBootstrapStarted = useRef(false);
  const telegramRecoveryPending = useRef(false);
  const explicitLogout = useRef(false);

  useEffect(() => {
    captureReferralStartParamFromFirstEntry();
  }, []);

  const restoreSession = useCallback(async (expected?: AuthSessionExpectation) => {
    const authorization = getAuthAuthorizationHeader();
    if (!readAuthSession() && !isDemoBackendMode()) {
      setState({
        status: "anonymous",
        context: null,
        errorCode: null,
      });
      return null;
    }
    setState((current) => ({
      status: "restoring",
      context: current.context,
      errorCode: null,
    }));
    try {
      const context = await fetchAuthSessionContext(expected);
      if (getAuthAuthorizationHeader() !== authorization) return null;
      await consumeReferralStartParamForRestoredSession(context);
      if (getAuthAuthorizationHeader() !== authorization) return null;
      setState({
        status: "authenticated",
        context,
        errorCode: null,
      });
      return context;
    } catch (error) {
      if (errorCode(error) === "AUTH_SESSION_REPLACED" ||
          (getAuthAuthorizationHeader() && getAuthAuthorizationHeader() !== authorization)) return null;
      if (expected && errorCode(error) === "AUTH_SESSION_CONTEXT_MISMATCH") {
        forgetResolvedDisplayOwner();
        clearAuthSession();
        clearDemoSession();
        setState({status: "error", context: null, errorCode: errorCode(error)});
        return null;
      }
      if (!readAuthSession() && isDemoBackendMode()) {
        setState({ status: "anonymous", context: null, errorCode: null });
        return null;
      }
      if (!readAuthSession()) {
        setState({
          status: "anonymous",
          context: null,
          errorCode: null,
        });
        return null;
      }
      setState({
        status: "error",
        context: null,
        errorCode: errorCode(error),
      });
      return null;
    }
  }, []);


  useEffect(() => subscribeAuthSessionInvalidation((reason) => {
    // Only rejection of the actual current credential may request a new
    // signed Telegram login. Local cleanup/logout must never trigger it.
    if (reason === "server_rejected" && !explicitLogout.current
      && !telegramLoginFlight.current && getTelegramInitData()) {
      telegramRecoveryPending.current = true;
    }
    guestBootstrapStarted.current = false;
    setState({
      status: "anonymous",
      context: null,
      errorCode: null,
    });
  }), []);

  const loginTelegram = useCallback((username?: string): Promise<AuthSessionContext> => {
    if (telegramLoginFlight.current) return telegramLoginFlight.current;
    const initData = getTelegramInitData();
    if (!initData) return Promise.reject(new Error("TELEGRAM_INIT_DATA_UNAVAILABLE"));
    explicitLogout.current = false;
    telegramRecoveryPending.current = false;
    telegramBootstrapStarted.current = true;
    const flight = Promise.resolve().then(async () => {
      // Do not reuse browser/TEST credentials. Preserve the already resolved
      // same-principal display snapshot during a transient Telegram re-login.
      beginDisplayOwnerResolution();
      clearAuthSession();
      clearDemoSession();
      setState({status: "authenticating", context: null, errorCode: null});
      try {
        const issued = await completeTelegramSessionLogin(initData, username);
        const context = await fetchAuthSessionContext({
          provider: "telegram", global_id: issued.global_id,
        });
        setState({status: "authenticated", context, errorCode: null});
        noteTutorialRegistration(context.global_id, issued.account_outcome);
        noteTutorialFirstEntry(context.global_id, issued.tutorial_first_entry === true);
        return context;
      } catch (error) {
        if (errorCode(error) === "AUTH_SESSION_CONTEXT_MISMATCH") {
          forgetResolvedDisplayOwner();
          clearAuthSession();
        }
        // Do not fall back to a browser guest when signed Telegram login fails.
        // Keep a successfully issued credential on transient context-read errors.
        setState({status: "error", context: null, errorCode: errorCode(error)});
        throw error;
      }
    });
    telegramLoginFlight.current = flight;
    const release = () => {
      if (telegramLoginFlight.current === flight) telegramLoginFlight.current = null;
    };
    void flight.then(release, release);
    return flight;
  }, []);

  const bootstrapTelegram = useCallback(() => {
    if (!getTelegramInitData() || telegramBootstrapStarted.current) return;
    telegramBootstrapStarted.current = true;
    void (async () => {
      // The native bridge can restore the previously verified display before
      // waiting on Render. It never supplies or restores API credentials.
      await restoreTelegramDeviceCache(queryClient).catch(() => undefined);
      if (!getTelegramInitData() || explicitLogout.current) return;
      const owner = getTelegramUser()?.id ? resolvedDisplayOwner() : null;
      if (readAuthSession() && !currentDemoSessionScope() && owner) {
        // The local association selects a restore attempt; the server must confirm
        // its provider and Global ID. It never grants authorization.
        void restoreSession({provider: "telegram", global_id: owner}).then((context) => {
          if (!context && !readAuthSession()) void loginTelegram().catch(() => undefined);
        });
      } else {
        void loginTelegram().catch(() => undefined);
      }
    })();
  }, [loginTelegram, restoreSession, queryClient]);

  useEffect(() => {
    const credential = readAuthSession();
    const signedTelegramData = getTelegramInitData();
    if (signedTelegramData) {
      bootstrapTelegram();
      return;
    }
    if (credential || isDemoBackendMode()) {
      if (isDemoBackendMode() && !signedTelegramData && credential &&
          currentDemoSessionScope() === "guest") {
        // A real page visit renews the 48-hour server lease, including
        // recovery after Render restarts; background polling never renews it.
        guestBootstrapStarted.current = true;
        void (async () => {
          await issueDemoGuest();
          const context = await fetchAuthSessionContext();
          setState({status: "authenticated", context, errorCode: null});
        })().catch((error) => {
          guestBootstrapStarted.current = false;
          if (errorCode(error) === "AUTH_SESSION_REPLACED" ||
              errorCode(error) === "DEMO_SESSION_REPLACED") return;
          void restoreSession();
        });
      } else {
        void restoreSession();
      }
    }
  }, [restoreSession, bootstrapTelegram]);

  useEffect(() => {
    if (state.status !== "anonymous") return;
    if (telegramRecoveryPending.current && !explicitLogout.current) {
      // Consume once. Never replay the rejected financial/wallet operation.
      telegramRecoveryPending.current = false;
      void loginTelegram().catch(() => undefined);
      return;
    }
    bootstrapTelegram();
  }, [bootstrapTelegram, loginTelegram, state.status]);

  useEffect(() => {
    if (!isDemoBackendMode() || state.status !== "anonymous" ||
        readAuthSession() || getTelegramInitData() || guestBootstrapStarted.current) return;
    guestBootstrapStarted.current = true;
    setState({status: "authenticating", context: null, errorCode: null});
    void (async () => {
      await issueDemoGuest();
      const context = await fetchAuthSessionContext();
      setState({status: "authenticated", context, errorCode: null});
    })().catch((error) => {
      guestBootstrapStarted.current = false;
      if (errorCode(error) === "DEMO_SESSION_REPLACED" || errorCode(error) === "AUTH_SESSION_REPLACED") return;
      // A temporary context/read failure does not revoke a server-issued session.
      // Actual 401 invalidation is scoped to the credential used by transport.
      setState({status: "error", context: null, errorCode: errorCode(error)});
    });
  }, [state.status]);

  const loginTon = useCallback(async (proofRequest: unknown, username?: string) => {
    beginDisplayOwnerResolution(true);
    setState((current) => ({
      status: "authenticating",
      context: current.context,
      errorCode: null,
    }));
    try {
      const issued = await completeTonProofLogin(proofRequest, username);
      clearDemoSession(); // Verified TON Proof supersedes guest/operator session hints.
      const context = await fetchAuthSessionContext({ provider: "ton", global_id: issued.global_id });
      noteTutorialRegistration(context.global_id, issued.account_outcome);
      setState({
        status: "authenticated",
        context,
        errorCode: null,
      });
      return context;
    } catch (error) {
      setState({
        status: readAuthSession() ? "error" : "anonymous",
        context: null,
        errorCode: errorCode(error),
      });
      throw error;
    }
  }, []);

  const stateRef=useRef(state);stateRef.current=state;
  useEffect(() => {
    if (state.status !== "authenticated") return;
    let active = true;
    // Reads started while restoring a cached owner may have used an expired
    // credential. Refresh after server proof is ready, without replaying writes.
    void queryClient.cancelQueries({type: "active"}).then(async () => {
      if (!active) return;
      window.dispatchEvent(new Event("efhc:activity-sync"));
      await queryClient.refetchQueries({type: "active"});
    });
    return () => { active = false; };
  }, [state.status, state.context, queryClient]);
  useEffect(()=>{
    const activity=()=>{
      const status=stateRef.current.status;
      if (telegramLoginFlight.current || status === "restoring" || status === "authenticating") return;
      if (getTelegramInitData()) {
        if (!telegramBootstrapStarted.current) { bootstrapTelegram(); return; }
        if (status === "authenticated") return;
        const owner = getTelegramUser()?.id ? resolvedDisplayOwner() : null;
        if (owner && readAuthSession() && !currentDemoSessionScope()) {
          void restoreSession({provider: "telegram", global_id: owner});
        }
        return;
      }
      if (status !== "authenticated" && (readAuthSession() || isDemoBackendMode())) void restoreSession();
    };
    window.addEventListener("efhc:local-activity",activity);
    return()=>window.removeEventListener("efhc:local-activity",activity);
  },[bootstrapTelegram,restoreSession]);

  const loginDemo = useCallback(async (password: string): Promise<AuthSessionContext> => {
    if (!isDemoBackendMode()) throw new Error("DEMO_BACKEND_DISABLED");
    await issueDemoLogin(password);
    const context = await fetchAuthSessionContext();
    setState({ status: "authenticated", context, errorCode: null });
    return context;
  }, []);

  const loginDemoVisual = useCallback(async (key: string): Promise<AuthSessionContext> => {
    if (!isDemoBackendMode()) throw new Error("DEMO_BACKEND_DISABLED");
    await issueDemoVisual(key);
    const context = await fetchAuthSessionContext();
    setState({ status: "authenticated", context, errorCode: null });
    return context;
  }, []);

  const selectDemoGlobalId = useCallback(async (globalId: string): Promise<AuthSessionContext> => {
    if (!isDemoBackendMode()) throw new Error("DEMO_BACKEND_DISABLED");
    // The backend validates owner existence and issues a new session token.
    await issueDemoSelection(globalId);
    const context = await fetchAuthSessionContext();
    setState({ status: "authenticated", context, errorCode: null });
    if (typeof window !== "undefined") window.dispatchEvent(new Event("efhc:activity-sync"));
    return context;
  }, []);

  const logout = useCallback(async () => {
    explicitLogout.current = true;
    telegramRecoveryPending.current = false;
    try {
      if (isDemoBackendMode() && currentDemoSessionScope()) await revokeDemoLogin();
      else await revokeAuthSession();
    } finally {
      clearAuthSession();
      clearDemoSession();
      forgetSignedOutUser(queryClient);
      forgetResolvedDisplayOwner();
      // Do not automatically reissue a public guest after explicit sign-out.
      guestBootstrapStarted.current = true;
      telegramBootstrapStarted.current = true;
      setState({
        status: "anonymous",
        context: null,
        errorCode: null,
      });
    }
  }, []);

  const controller = useMemo<AuthSessionController>(() => ({
    ...state,
    restoreSession,
    logout,
    loginTelegram,
    loginTon,
    loginDemo,
    loginDemoVisual,
    selectDemoGlobalId,
  }), [
    state,
    restoreSession,
    logout,
    loginTelegram,
    loginTon,
    loginDemo,
    loginDemoVisual,
    selectDemoGlobalId,
  ]);

  return (
    <AuthSessionStore.Provider value={controller}>
      {props.children}
    </AuthSessionStore.Provider>
  );
}

export function useAuthSessionController(): AuthSessionController {
  const value = useContext(AuthSessionStore);
  if (!value) {
    throw new Error("AUTH_SESSION_PROVIDER_REQUIRED");
  }
  return value;
}
const useBeforePaintEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

export function useAuthOwnerGlobalId(): AuthSessionContext["global_id"] | null {
  const session = useAuthSessionController();
  const authenticated = session.status === "authenticated" ? session.context?.global_id ?? null : null;
  const [cachedId, setCachedId] = useState<AuthSessionContext["global_id"] | null>(null);
  useBeforePaintEffect(() => {
    // This association was recorded from a validated server session. It keeps
    // same-owner display/cache stable through transport failures, not API rights.
    const update = () => setCachedId(resolvedDisplayOwner());
    update();
    return subscribeDisplayOwner(update);
  }, [session.status, authenticated]);
  return authenticated ?? cachedId;
}
