import React, { useContext } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useT } from "../../hooks/useT";
import { clearDownloadedDisplaySnapshots } from "../../lib/clearDownloadedDisplaySnapshots";
import { holdPwaActivationDuringMaintenance, notePwaPublicCacheCleared, requestPwaUpdate } from "../../lib/pwaUpdateRequest";
import type { UserSettings } from "../../lib/settings";
import { InterfaceCustomizationContext } from "../interface-settings/InterfaceCustomizationProvider";
import { Modal } from "../ui/Modal";

/** Emergency removal of downloaded pages and cached display data. */
function PwaMaintenanceSection(): React.JSX.Element {
  const t = useT();
  const queryClient = useQueryClient();
  const [clearing, setClearing] = React.useState(false);
  const [clearOutcome, setClearOutcome] = React.useState<
    "cleared" | "unavailable" | "failed" | null
  >(null);
  async function clearPublicCache(): Promise<void> {
    if (clearing) return;
    const releaseActivation = holdPwaActivationDuringMaintenance();
    // Discovery starts on the same user action, independent of cache outcome.
    void requestPwaUpdate({force:true});
    setClearing(true);
    setClearOutcome(null);
    try {
      if (typeof navigator === "undefined" ||
          !("serviceWorker" in navigator)) {
        setClearOutcome("unavailable");
        return;
      }
      const active = navigator.serviceWorker.controller;
      if (!active) {
        setClearOutcome("unavailable");
        return;
      }
      // Explicit emergency maintenance. The active scoped Serwist worker
      // owns its public caches; this request does not reload or change auth.
      const reply = await new Promise<{status?: string}>((resolve,reject) => {
        const channel = new MessageChannel();
        let finished = false;
        const finish = (result: {status?: string} | null) => {
          if (finished) return;
          finished = true;
          window.clearTimeout(timeout);
          channel.port1.close();
          if (result) resolve(result);
          else reject(new Error("EFHC_PUBLIC_CACHE_TIMEOUT"));
        };
        const timeout = window.setTimeout(() => finish(null),8000);
        channel.port1.onmessage = event => finish(event.data);
        try {
          active.postMessage({type:"EFHC_PWA_EMERGENCY_CLEAR_CACHE"},[channel.port2]);
        } catch { finish(null); }
      });
      if (reply.status !== "cleared" && reply.status !== "empty") {
        setClearOutcome("failed");
        return;
      }
      notePwaPublicCacheCleared();
      await clearDownloadedDisplaySnapshots(queryClient);
      setClearOutcome("cleared");
    } catch {
      setClearOutcome("failed");
    } finally {
      releaseActivation();
      setClearing(false);
    }
  }

  return (
    <div className="efhc-profile-pwa-maintenance" data-profile-settings-maintenance="visible">
      <div className="efhc-profile-source-settings">
        <div className="standalone-settings-row">
          <span>{t("pwa.clear_public_label")}</span>
          <button
            type="button"
            className="source-button secondary standalone-setting-toggle"
            data-pwa-clear-public-cache="true"
            disabled={clearing}
            onClick={() => void clearPublicCache()}
          >
            {t(clearing ? "common.loading" : "pwa.clear_public_button")}
          </button>
        </div>
        {clearOutcome ? (
          <small role="status">
            {t(clearOutcome === "cleared" ? "pwa.clear_public_done"
              : clearOutcome === "unavailable" ? "pwa.unavailable"
              : "pwa.clear_public_failed")}
          </small>
        ) : null}
      </div>
    </div>
  );
}

type SettingName = "reduce_motion" | "sfx_enabled" | "haptics_enabled" | "music_enabled";

const SETTINGS: ReadonlyArray<Readonly<{ key: SettingName; title: string }>> = [
  { key: "reduce_motion", title: "profile.reduce_motion" },
  { key: "sfx_enabled", title: "profile.ui_sounds" },
  { key: "haptics_enabled", title: "profile.haptic_feedback" },
  { key: "music_enabled", title: "profile.background_music" },
];

/** Compact four-setting overlay from the physical account reference.
 *  The canonical settings store still persists the values for every device.
 */
export function ProfileSettingsDialog(props: {
  open: boolean;
  onClose: () => void;
  settings: UserSettings;
  setSettings: (next: UserSettings) => void;
}): React.JSX.Element {
  const t = useT();
  const { colorThemeId } = useContext(InterfaceCustomizationContext);

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      title={t("profile.settings_title")}
      referenceLayout="settings"
      portalColorThemeId={colorThemeId}
    >
      <div className="efhc-profile-source-settings" data-profile-settings-compact="four">
        {SETTINGS.map(({ key, title }) => {
          const active = props.settings[key];
          return (
            <div className="standalone-settings-row" key={key} data-setting-row={key}>
              <span>{t(title)}</span>
              <button
                type="button"
                className={active ? "source-button standalone-setting-toggle" : "source-button secondary standalone-setting-toggle"}
                data-setting={key}
                data-active={active ? "true" : "false"}
                aria-pressed={active}
                onClick={() => props.setSettings({ ...props.settings, [key]: !active })}
              >
                {t(active ? "common.on" : "common.off")}
              </button>
            </div>
          );
        })}
      </div>
      <PwaMaintenanceSection />
      <style jsx global>{`
        .efhc-modal-overlay[data-modal-reference-layout="settings"] {
          align-items: center;
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog {
          --tg-secondary-bg: #05070b;
          box-shadow: none;
        }
        @supports (background: color-mix(in srgb, black 94%, blue 6%)) {
          .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
          .efhc-reference-settings-dialog {
            --tg-secondary-bg: color-mix(in srgb, #05070b 94%, var(--efhc-ct-accent) 6%);
          }
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog .standalone-settings-row {
          background: transparent;
          box-shadow: none;
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog .standalone-settings-row:not(:last-child) {
          border-bottom-color: rgba(var(--efhc-ct-accent-rgb), .19);
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog .standalone-setting-toggle {
          background: rgba(var(--efhc-ct-accent-rgb), .06);
          border-color: rgba(var(--efhc-ct-accent-rgb), .32);
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog .standalone-setting-toggle[data-active="true"] {
          background: rgba(var(--efhc-ct-accent-rgb), .18);
          border-color: rgba(var(--efhc-ct-accent-rgb), .60);
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog button:focus-visible {
          outline: 2px solid var(--efhc-ct-accent);
          outline-offset: 2px;
        }
        [data-modal-reference-layout="settings"] .efhc-settings-header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: .75rem;
          margin: 0 0 .68rem;
          padding: 0;
          border: 0;
          background: transparent;
        }
        [data-modal-reference-layout="settings"] [data-profile-settings-maintenance] {
          margin-top: .65rem;
          padding-top: .65rem;
          border-top: 1px solid rgba(var(--efhc-ct-accent-rgb), .19);
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog .efhc-modal-close {
          display: grid;
          place-items: center;
          --efhc-settings-close-size: max(2.3rem, 44px);
          width: var(--efhc-settings-close-size);
          height: var(--efhc-settings-close-size);
          min-width: var(--efhc-settings-close-size);
          min-height: var(--efhc-settings-close-size);
          flex: 0 0 var(--efhc-settings-close-size);
          border-radius: 50%;
          padding: 0;
          font-size: 1.25rem;
          line-height: 1;
        }
        [data-modal-reference-layout="settings"] [data-profile-settings-maintenance] small {
          display: block;
          margin-top: .35rem;
        }
      `}</style>
    </Modal>
  );
}
