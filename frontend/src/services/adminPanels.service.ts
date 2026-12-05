import { ADMIN_PANELS_PANEL_ID_PATH } from "../lib/api/generated/adminSeams";
import { adminLinkedRequest } from "./adminLinked.service";

export async function supportsPanelLifecycleReason(panelId: string): Promise<boolean> {
  const panel = await adminLinkedRequest<{ id: string; lifecycle_reason_supported?: boolean }>({
    path: ADMIN_PANELS_PANEL_ID_PATH.replace("{panel_id}", panelId),
    method: "GET",
  });
  return String(panel.id) === panelId && panel.lifecycle_reason_supported === true;
}
