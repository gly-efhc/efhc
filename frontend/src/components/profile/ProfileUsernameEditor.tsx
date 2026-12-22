import { tutorialProfileSaved } from "../../features/tutorial/tutorial-state";
import React, { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../../demo/session";
import { useT } from "../../hooks/useT";
import { apiRequest } from "../../lib/api";
import { pageEntryOptions } from "../../lib/queryClient";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../../lib/auth-session";
import { queryKeys } from "../../queries/queryKeys";
import type { SyncSnapshot } from "../../services/snapshot.service";

const usernameResponse = z.object({
  global_id: z.string().regex(/^\d{10}$/),
  username: z.string().nullable(),
});

export function ProfileUsernameEditor({ confirmWithCheck = false, onConfirmed, onCancel, initialName = "" }: {
  confirmWithCheck?: boolean; onConfirmed?: () => void; onCancel?: () => void; initialName?: string;
} = {}) {
  const t = useT();
  const auth = useAuthSessionController();
  const owner = auth.status === "authenticated" ? auth.context?.global_id ?? null : null;
  const canEdit = Boolean(owner) && !isDemoGuestSession() && !/guest|visual/i.test(auth.context?.provider || "");
  const activeOwner = useRef(owner);
  activeOwner.current = owner;
  const client = useQueryClient();
  const key = ["profile", owner, "username"] as const;
  const editorRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState(false);
  const [saved, setSaved] = useState(false);
  const profile = useQuery({
    queryKey: key,
    ...pageEntryOptions(Boolean(owner)),
    queryFn: async ({ signal }) => {
      const result = usernameResponse.parse(await apiRequest<unknown>("/profile/avatar/username", "GET", { signal }));
      if (result.global_id !== owner) throw new Error("PROFILE_OWNER_MISMATCH");
      return result;
    },
  });
  const save = useMutation({
    mutationFn: async (name: string) => {
      const actor = getAuthAuthorizationHeader();
      const revision = getAuthSessionRevision();
      if (!owner || !actor || !canEdit) throw new Error("PROFILE_AUTH_REQUIRED");
      const stillCurrent = () => activeOwner.current === owner
        && getAuthSessionRevision() === revision
        && getAuthAuthorizationHeader() === actor;
      const result = usernameResponse.parse(await apiRequest<unknown>("/profile/avatar/username", "PUT", {
        body: { username: name },
        headers: { Authorization: actor },
        beforeSend: stillCurrent,
      }));
      if (!stillCurrent() || result.global_id !== owner || result.username !== name) throw new Error("PROFILE_OWNER_MISMATCH");
      return { result, stillCurrent };
    },
    onSuccess: async ({ result, stillCurrent }) => {
      if (!owner || !stillCurrent()) return;
      const snapshotKey = queryKeys.snapshot.current(owner);
      await Promise.all([client.cancelQueries({ queryKey: key }), client.cancelQueries({ queryKey: snapshotKey })]);
      if (!stillCurrent()) return;
      client.setQueryData(key, result);
      // Only the server-confirmed name changes; do not advance financial snapshot freshness.
      const snapshotState = client.getQueryState(snapshotKey);
      client.setQueryData<SyncSnapshot>(snapshotKey, (previous) =>
        previous?.profile.global_id === owner
          ? { ...previous, profile: { ...previous.profile, username: result.username } } : previous,
        { updatedAt: snapshotState?.dataUpdatedAt });
      setDraft(null);
      setSaved(true);
      void client.invalidateQueries({ queryKey: queryKeys.snapshot.current(owner) });
      void client.invalidateQueries({ queryKey: queryKeys.account.current(owner) });
      void client.invalidateQueries({ queryKey: ["ranks", owner] });
      void client.invalidateQueries({ queryKey: ["referrals", owner] });
      onConfirmed?.();
      tutorialProfileSaved("name");
    },
    onError: () => { if (activeOwner.current === owner) setError(true); },
  });
  const value = draft ?? profile.data?.username ?? initialName;
  const clean = value.trim();
  const changed = draft !== null && clean !== (profile.data?.username ?? initialName).trim();
  const canSave = Boolean(canEdit && profile.data && clean && changed && !save.isPending);
  // A tap outside cancels the draft without interfering with the tapped control.
  // Do not dismiss an already submitted operation until its server response.
  useEffect(() => {
    if (!onCancel || save.isPending) return;
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && editorRef.current && !editorRef.current.contains(event.target)) onCancel();
    };
    document.addEventListener("pointerdown", dismissOutside, true);
    return () => document.removeEventListener("pointerdown", dismissOutside, true);
  }, [onCancel, save.isPending]);
  return (
    <div ref={editorRef} className="efhc-profile-inline-username" data-profile-username-inline="true">
      <label className="sr-only" htmlFor="efhc-profile-username">{t("profile.username_label")}</label>
      <form className="efhc-profile-avatar-username-row" onSubmit={(event) => {
        event.preventDefault();
        if (!canSave) return;
        setError(false); setSaved(false); save.mutate(clean);
      }}>
      <input id="efhc-profile-username" className="efhc-profile-avatar-url-input" type="text"
        autoComplete="nickname" value={value} maxLength={64}
        disabled={!canEdit || !profile.data || save.isPending}
        onChange={(event) => { setDraft(event.target.value); setError(false); setSaved(false); }} />
      <div className="efhc-profile-avatar-url-actions">
        <button type={changed ? "submit" : "button"} disabled={changed ? !canSave : save.isPending}
          aria-label={t(changed ? "common.save" : "common.cancel")} title={t(changed ? "common.save" : "common.cancel")}
          onClick={changed ? undefined : onCancel}>
          {changed ? (confirmWithCheck ? <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6" /></svg> : t("common.save"))
            : <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>}
        </button>
      </div>
      </form>
      <div aria-live="polite" className="text-xs" data-user-feedback-kind={error || profile.isError ? "error" : saved ? "neutral" : undefined}>
        {profile.isError ? t("common.load_error") : error ? t("common.error") : profile.isPending ? t("common.loading") : saved ? t("profile.username_saved") : null}
      </div>
    </div>
  );
}
