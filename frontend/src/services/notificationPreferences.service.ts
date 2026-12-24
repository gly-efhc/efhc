import { apiRequest } from "../lib/api";
import { notificationPreferencesSchema, type NotificationPreferences } from "./snapshot.service";

type NotificationPreferenceChanges = {
  expected_revision: number;
  enabled?: boolean;
  language?: NonNullable<NotificationPreferences["language"]>;
};

/** Explicit owner setting; never invoked by a generic refresh/reset. */
export async function updateNotificationPreferences(
  changes: NotificationPreferenceChanges,
  signal: AbortSignal,
  authorization: string,
  beforeSend: () => boolean,
): Promise<NotificationPreferences> {
  return notificationPreferencesSchema.parse(await apiRequest<unknown>(
    "/profile/notifications", "PATCH", {
      body: changes, signal, beforeSend, headers: { Authorization: authorization },
    },
  ));
}
