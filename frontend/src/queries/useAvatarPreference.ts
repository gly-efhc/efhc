/** Owner-keyed server avatar state. No localStorage/Telegram CloudStorage authority. */
import { useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { apiRequest } from "../lib/api";
import { pageEntryOptions } from "../lib/queryClient";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import {
  avatarEnvelopeSchema, avatarSourcesSchema, ICON_FALLBACK, resolveAvatar,
  type AvatarEnvelope, type AvatarPreference,
} from "../lib/avatarPreference";

const avatarPath = "/profile/avatar?include_crop=true&include_saved_url=true";
const avatarKey = (id: string) => ["profile", id, "avatar"] as const;
const sourcesKey = (id: string) => ["profile", id, "avatar-sources"] as const;

export function useAvatarPreference(includeAvailableSources = false) {
  const owner = useAuthOwnerGlobalId();
  const id = owner ? String(owner) : "";
  const enabled = Boolean(id);
  const queryClient = useQueryClient();
  const currentOwner = useRef(id);
  // Pin the owner and credential across asynchronous reads and writes.
  currentOwner.current = id;
  const pinSession = (expectedOwner: string) => {
    const actor = getAuthAuthorizationHeader();
    const revision = getAuthSessionRevision();
    if (!expectedOwner || currentOwner.current !== expectedOwner || !actor) throw new Error("PROFILE_AUTH_REQUIRED");
    const stillCurrent = () => currentOwner.current === expectedOwner
      && getAuthSessionRevision() === revision && getAuthAuthorizationHeader() === actor;
    return { headers: { Authorization: actor }, stillCurrent };
  };
  const preferenceQuery = useQuery({
    queryKey: avatarKey(id), enabled,
    queryFn: async ({ signal }) => {
      const { headers, stillCurrent } = pinSession(id);
      const result = avatarEnvelopeSchema.parse(await apiRequest<unknown>(avatarPath, "GET", {
        signal, headers, beforeSend: stillCurrent,
      }));
      if (!stillCurrent()) throw new Error("PROFILE_OWNER_MISMATCH");
      return result;
    },
  });
  const sourcesQuery = useQuery({
    queryKey: sourcesKey(id),
    ...pageEntryOptions(enabled && (includeAvailableSources || preferenceQuery.data?.preference.selection.kind === "provider")),
    queryFn: async ({ signal }) => {
      const { headers, stillCurrent } = pinSession(id);
      const result = avatarSourcesSchema.parse(await apiRequest<unknown>("/profile/avatar/sources", "GET", {
        signal, headers, beforeSend: stillCurrent,
      }));
      if (!stillCurrent()) throw new Error("PROFILE_OWNER_MISMATCH");
      return result;
    },
  });
  const avatar = preferenceQuery.data
    ? resolveAvatar(preferenceQuery.data.preference, sourcesQuery.data?.items ?? [])
    : ICON_FALLBACK;
  const save = useMutation({
    mutationFn: async (next: { preference: AvatarPreference; expectedRevision: number; ownerAtStart: string; removeSavedUrl?: boolean }) => {
      const { headers, stillCurrent } = pinSession(next.ownerAtStart);
      const key = avatarKey(next.ownerAtStart);
      await queryClient.cancelQueries({ queryKey: key, exact: true });
      if (!stillCurrent()) throw new Error("PROFILE_OWNER_MISMATCH");
      const result = avatarEnvelopeSchema.parse(await apiRequest<unknown>(next.removeSavedUrl ? avatarPath + "&remove_saved_url=true" : avatarPath, "PUT", {
        body: { preference: next.preference, expectedRevision: next.expectedRevision },
        headers, beforeSend: stillCurrent,
      }));
      if (!stillCurrent() || result.revision !== next.expectedRevision + 1) throw new Error("PROFILE_OWNER_MISMATCH");
      await queryClient.cancelQueries({ queryKey: key, exact: true });
      if (!stillCurrent()) throw new Error("PROFILE_OWNER_MISMATCH");
      queryClient.setQueryData<AvatarEnvelope>(key, (previous) =>
        previous && previous.revision > result.revision ? previous : result);
      return result;
    },
  });
  return { owner: id, preferenceQuery, sourcesQuery, avatar, save };
}
