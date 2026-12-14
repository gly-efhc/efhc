import { pageEntryOptions } from "../../lib/queryClient";
import React, { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../../demo/session";
import { useT } from "../../hooks/useT";
import { apiRequest } from "../../lib/api";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../../lib/auth-session";
import { queryKeys } from "../../queries/queryKeys";

const usernameResponse = z.object({
  global_id: z.string().regex(/^\d{10}$/),
  username: z.string().nullable(),
});

export function ProfileUsernameEditor() {
  const t = useT();
  const auth = useAuthSessionController();
  const owner = auth.status === "authenticated" ? auth.context?.global_id ?? null : null;
  const canEdit = Boolean(owner) && !isDemoGuestSession();
  const activeOwner = useRef(owner);
  activeOwner.current = owner;
  const client = useQueryClient();
  const key = ["profile", owner, "username"] as const;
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
      await client.cancelQueries({ queryKey: key });
      if (!stillCurrent()) return;
      client.setQueryData(key, result);
      setDraft(null);
      setSaved(true);
      void client.invalidateQueries({ queryKey: queryKeys.snapshot.current(owner) });
      void client.invalidateQueries({ queryKey: queryKeys.account.current(owner) });
      void client.invalidateQueries({ queryKey: ["ranks", owner] });
      void client.invalidateQueries({ queryKey: ["referrals", owner] });
    },
    onError: () => { if (activeOwner.current === owner) setError(true); },
  });
  const value = draft ?? profile.data?.username ?? "";
  const clean = value.trim();
  return (
    <div className="efhc-profile-avatar-settings-group">
      <label className="efhc-profile-avatar-settings-label" htmlFor="efhc-profile-username">{t("profile.username_label")}</label>
      <div className="efhc-profile-avatar-username-row">
      <input id="efhc-profile-username" className="efhc-profile-avatar-url-input" type="text"
        autoComplete="nickname" value={value} maxLength={64}
        disabled={!canEdit || !profile.data || save.isPending}
        onChange={(event) => { setDraft(event.target.value); setError(false); setSaved(false); }} />
      <div className="efhc-profile-avatar-url-actions">
        <button type="button" disabled={!canEdit || !profile.data || !clean || clean === profile.data.username || save.isPending}
          onClick={() => { setError(false); setSaved(false); save.mutate(clean); }}>{t("common.save")}</button>
      </div>
      </div>
      <div aria-live="polite" className="text-xs" data-user-feedback-kind={error || profile.isError ? "error" : saved ? "neutral" : undefined}>
        {profile.isError ? t("common.load_error") : error ? t("common.error") : profile.isPending ? t("common.loading") : saved ? t("profile.username_saved") : null}
      </div>
    </div>
  );
}
