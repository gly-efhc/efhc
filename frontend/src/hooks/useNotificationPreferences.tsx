import { createContext, useContext, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAuthSessionController } from "../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../demo/session";
import { ApiError } from "../lib/api";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import { persistedNotificationLanguage } from "../lib/settings";
import { currentUserDataOwner } from "../lib/userDataCache";
import { queryKeys } from "../queries/queryKeys";
import { updateNotificationPreferences } from "../services/notificationPreferences.service";
import { notificationPreferencesSchema, type NotificationPreferences, type SyncSnapshot } from "../services/snapshot.service";
import type { Lang } from "../lib/i18n";
import type { PortugueseLocale } from "./usePortugueseLocale";
import type { useSnapshot } from "./useSnapshot";

type Language = NonNullable<NotificationPreferences["language"]>;
type Changes = { enabled?: boolean; language?: Language };
type VerifiedSnapshot = Pick<ReturnType<typeof useSnapshot>, "snap" | "verifiedRead" | "refreshing">;
type Failure = { scope: string; readId: number; key: string; mustRefresh: boolean; kind: "language" | "enabled" };
type Choice = { scope: string; language: Language; id: number };

export function notificationLanguage(lang: Lang, edition?: PortugueseLocale | null): Language {
  return lang === "pt" && edition === "pt-BR" ? "pt-BR" : lang;
}

/** Only the application shell owns this controller; no additional GET or polling. */
export function useNotificationPreferencesController(snapshot: VerifiedSnapshot, appScope: boolean) {
  const auth = useAuthSessionController();
  const client = useQueryClient();
  const revision = getAuthSessionRevision();
  const owner = auth.status === "authenticated" && auth.context &&
    ["telegram", "ton"].includes(auth.context.provider) && !isDemoGuestSession()
    ? auth.context.global_id : null;
  const scope = owner ? `${owner}:${revision}` : null;
  const verified = snapshot.verifiedRead;
  const live = Boolean(scope && owner && verified && verified.owner === owner &&
    verified.sessionRevision === revision && snapshot.snap?.profile.global_id === owner &&
    currentUserDataOwner() === owner);
  const preference = live ? snapshot.snap?.notification_preferences ?? null : null;
  const [pendingScope, setPendingScope] = useState<string | null>(null);
  const [choice, setChoice] = useState<Choice | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const initialLanguage = useRef<{ scope: string; locale: Language | null } | null>(null);
  if (scope !== initialLanguage.current?.scope) {
    // Capture existing owner-scoped legacy evidence at session entry, before
    // the owner-cache/layout bind can persist any reset/default settings.
    initialLanguage.current = scope && owner
      ? { scope, locale: persistedNotificationLanguage(owner, true) } : null;
  }
  const sequence = useRef(0);
  const consumedChoice = useRef(0);
  const attemptedBootstrap = useRef<string | null>(null);
  const flight = useRef<{ scope: string; controller: AbortController } | null>(null);
  const latestScope = useRef(scope);
  latestScope.current = scope;
  const currentFailure = failure && failure.scope === scope && failure.readId === verified?.readId ? failure : null;
  const blocked = Boolean(currentFailure?.mustRefresh);
  const canWrite = Boolean(appScope && live && preference && !blocked &&
    !snapshot.refreshing && pendingScope !== scope);

  useEffect(() => {
    return () => {
      const active = flight.current;
      if (active && active.scope === scope) {
        active.controller.abort();
        flight.current = null;
        setPendingScope(value => value === scope ? null : value);
      }
    };
  }, [scope]);

  function rememberLanguageChoice(language: Language, explicitTutorial = false): string | null {
    if ((!appScope && !explicitTutorial) || !scope || !owner || revision !== getAuthSessionRevision()) return null;
    setChoice({ scope, language, id: ++sequence.current });
    return owner;
  }

  async function send(changes: Changes): Promise<void> {
    if (!canWrite || !scope || !owner || !preference || !verified || flight.current) return;
    const authorization = getAuthAuthorizationHeader();
    if (!authorization || getAuthSessionRevision() !== revision || latestScope.current !== scope) return;
    const controller = new AbortController();
    const current = () => !controller.signal.aborted && latestScope.current === scope &&
      getAuthSessionRevision() === revision && getAuthAuthorizationHeader() === authorization &&
      currentUserDataOwner() === owner;
    const key = queryKeys.snapshot.current(owner);
    const cached = client.getQueryData<SyncSnapshot>(key);
    if (!cached || cached.profile.global_id !== owner ||
        cached.notification_preferences?.revision !== preference.revision || !current()) return;
    flight.current = { scope, controller };
    setPendingScope(scope);
    setFailure(null);
    const apply = async (result: NotificationPreferences) => {
      if (!current()) return;
      // A read started before this PATCH could otherwise overwrite the newer revision.
      await client.cancelQueries({ queryKey: key, exact: true });
      if (!current()) return;
      client.setQueryData<SyncSnapshot>(key, old => {
        if (!old || old.profile.global_id !== owner ||
            (old.notification_preferences?.revision ?? -1) > result.revision) return old;
        return { ...old, notification_preferences: result };
      });
    };
    try {
      const result = await updateNotificationPreferences(
        { expected_revision: preference.revision, ...changes },
        controller.signal, authorization, current,
      );
      await apply(result);
    } catch (error) {
      if (!current()) return;
      const conflict = error instanceof ApiError && error.status === 409;
      const payload = conflict ? error.payload : null;
      const detail = payload && typeof payload === "object"
        ? (payload as Record<string, unknown>).detail : null;
      const server = notificationPreferencesSchema.safeParse(detail && typeof detail === "object"
        ? (detail as Record<string, unknown>).current : null);
      const hasCurrent = server.success && server.data.revision >= preference.revision;
      if (hasCurrent && server.success) await apply(server.data);
      if (!current()) return;
      // A validated conflict projection already confirming the requested
      // language is a successful no-op, not an error or another write.
      if (conflict && hasCurrent && server.success && changes.language !== undefined &&
          changes.enabled === undefined && server.data.language === changes.language) return;
      setFailure({ scope, readId: verified.readId, mustRefresh: !hasCurrent,
        kind: changes.language ? "language" : "enabled",
        key: conflict ? "error.fallback_conflict" : "common.error" });
      // Never replay an ambiguous or conflicting PATCH automatically.
      // A conflict's validated server projection can be used for a NEW explicit
      // choice; absent that, wait for the existing ordinary snapshot refresh.
      if (!hasCurrent) await client.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
    } finally {
      if (flight.current?.controller === controller) {
        flight.current = null;
        setPendingScope(value => value === scope ? null : value);
      }
    }
  }

  // An explicit owner choice may arrive before /sync/me. It waits for its own
  // verified read; no queued choice can cross the session/Global ID boundary.
  useEffect(() => {
    if (!canWrite || !scope || !owner || !preference || flight.current) return;
    if (choice?.scope === scope && choice.id > consumedChoice.current) {
      consumedChoice.current = choice.id;
      attemptedBootstrap.current = scope;
      if (preference.language !== choice.language) void send({ language: choice.language });
      return;
    }
    if (preference.language !== null || attemptedBootstrap.current === scope) return;
    const persisted = persistedNotificationLanguage(owner) ??
      (initialLanguage.current?.scope === scope ? initialLanguage.current.locale : null);
    if (!persisted) return;
    attemptedBootstrap.current = scope;
    void send({ language: persisted });
  }, [canWrite, scope, owner, preference, choice, verified?.readId]);

  return {
    visible: Boolean(appScope && scope),
    preference: appScope ? preference : null,
    canWrite,
    pending: scope !== null && pendingScope === scope,
    errorKey: appScope ? currentFailure?.key ?? null : null,
    languageErrorKey: appScope && currentFailure?.kind === "language" ? currentFailure.key : null,
    rememberLanguageChoice,
    toggle: () => { if (preference) void send({ enabled: !preference.enabled }); },
  };
}

type NotificationControls = ReturnType<typeof useNotificationPreferencesController>;
export const NotificationPreferencesContext = createContext<(NotificationControls & {
  chooseLanguage: (language: Lang, edition?: PortugueseLocale) => void;
}) | null>(null);
export function useNotificationPreferences() {
  return useContext(NotificationPreferencesContext);
}
