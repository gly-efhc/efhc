import React, { useContext } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { useT } from "../../hooks/useT";
import { usePortugueseLocale } from "../../hooks/usePortugueseLocale";
import { useNotificationPreferences } from "../../hooks/useNotificationPreferences";
import { probeAppReachability } from "../../lib/appReachability";
import { resetEfHcApplication } from "../../lib/fullPwaReset";
import { holdPwaActivationDuringMaintenance } from "../../lib/pwaUpdateRequest";
import {
  COUNTRY_HINT_EVENT,
  currentOwnerCountryHint,
  displayCountryPreference,
  normalizePreferredCountry,
  preferredCountryOptions,
} from "../../lib/preferredCountry";
import type { UserSettings } from "../../lib/settings";
import { profileSettingActive } from "../../lib/profileSettingPresentation";
import { InterfaceCustomizationContext } from "../interface-settings/InterfaceCustomizationProvider";
import { Modal } from "../ui/Modal";
import { CompactCountryCarousel } from "./CompactCountryCarousel";

type ClearReason = "pwa.clear_public_busy" | "pwa.clear_public_updating" |
  "pwa.clear_public_restart" | "pwa.clear_public_offline";

function SettingsActionLabel({ children }: { children: string }): React.JSX.Element {
  const ref = React.useRef<HTMLSpanElement>(null);
  React.useEffect(() => {
    const label = ref.current;
    const button = label?.parentElement;
    if (!label || !button) return;
    const fit = () => {
      label.style.removeProperty("font-size");
      const available = label.clientWidth;
      if (!available || label.scrollWidth <= available) return;
      const size = Number.parseFloat(getComputedStyle(label).fontSize);
      label.style.fontSize = `${size * (available - 1) / label.scrollWidth}px`;
    };
    fit();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(fit);
    observer?.observe(button);
    window.addEventListener("resize", fit);
    document.fonts?.addEventListener("loadingdone", fit);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", fit);
      document.fonts?.removeEventListener("loadingdone", fit);
    };
  }, [children]);
  return <span ref={ref} data-settings-action-label="true">{children}</span>;
}

/** Explicit full application reset, retaining authenticated Global ID. */
function PwaMaintenanceSection(): React.JSX.Element {
  const t = useT();
  const queryClient = useQueryClient();
  const [clearing, setClearing] = React.useState(false);
  const [clearOutcome, setClearOutcome] = React.useState<
    "cleared" | "unavailable" | "other-window" | "failed" | null
  >(null);
  const [clearReason, setClearReason] = React.useState<ClearReason | null>(null);
  async function clearPublicCache(): Promise<void> {
    if (clearing) return;
    const releaseActivation = holdPwaActivationDuringMaintenance();
    setClearing(true);
    setClearOutcome(null);
    setClearReason(null);
    try {
      if (!navigator.onLine && !(await probeAppReachability()) && !navigator.onLine) {
        setClearReason("pwa.clear_public_offline");
        setClearOutcome("unavailable");
        return;
      }
      if (!navigator.serviceWorker?.controller) {
        setClearOutcome("unavailable");
        return;
      }
      await resetEfHcApplication(queryClient);
    } catch (error) {
      const reason = error instanceof Error ? error.message : "";
      if (reason === "EFHC_RESET_OTHER_WINDOW") setClearOutcome("other-window");
      else {
        setClearOutcome("failed");
        switch (reason) {
          case "EFHC_RESET_PENDING_PAYMENT":
          case "EFHC_RESET_PENDING_PAYOUT":
          case "EFHC_RESET_PENDING_MUTATION":
          case "EFHC_RESET_BUSY": setClearReason("pwa.clear_public_busy"); break;
          case "EFHC_RESET_INSTALLING": setClearReason("pwa.clear_public_updating"); break;
          // A release check failure uses the general reset failure above.
          case "EFHC_RESET_TIMEOUT":
          case "EFHC_RESET_UNAVAILABLE": setClearReason("pwa.clear_public_restart"); break;
        }
      }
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
            className="standalone-setting-toggle"
            data-efhc-ordinary-action="true"
            data-pwa-clear-public-cache="true"
            disabled={clearing}
            onClick={() => void clearPublicCache()}
          >
            <SettingsActionLabel>{t(clearing ? "common.loading" : "pwa.clear_public_button")}</SettingsActionLabel>
          </button>
        </div>
        {clearOutcome ? (
          <small role="status" data-pwa-reset-outcome={clearOutcome} data-user-feedback-kind={clearOutcome === "cleared" ? "neutral" : "error"}>
            {t(clearReason ?? (clearOutcome === "cleared" ? "pwa.clear_public_done"
              : clearOutcome === "other-window" ? "pwa.clear_public_other_window"
              : clearOutcome === "unavailable" ? "pwa.unavailable"
              : "pwa.clear_public_failed"))}
          </small>
        ) : null}
      </div>
    </div>
  );
}

// Temporarily hidden during development; keep the picker and saved preferences.
const SHOW_COUNTRY_PICKER = false;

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
  const portugueseLocale = usePortugueseLocale();
  const { colorThemeId } = useContext(InterfaceCustomizationContext);
  const owner = useAuthOwnerGlobalId();
  const notifications = useNotificationPreferences();
  const [countryHeight, setCountryHeight] = React.useState<number | null>(null);
  const countryOpen = SHOW_COUNTRY_PICKER && countryHeight !== null;
  React.useEffect(() => {
    if (!props.open) setCountryHeight(null);
  }, [props.open]);
  const [countryHint, setCountryHint] = React.useState<{ owner: string | null; value: string | null } | null>(null);
  React.useEffect(() => {
    if (!SHOW_COUNTRY_PICKER || !props.open) return;
    const update = () => setCountryHint({ owner, value: currentOwnerCountryHint() });
    update();
    window.addEventListener(COUNTRY_HINT_EVENT, update);
    return () => window.removeEventListener(COUNTRY_HINT_EVENT, update);
  }, [props.open, owner]);
  const countries = React.useMemo(
    () => SHOW_COUNTRY_PICKER && props.open ? preferredCountryOptions(portugueseLocale ?? props.settings.lang) : [],
    [props.open, props.settings.lang, portugueseLocale],
  );

  return (
    <Modal
      open={props.open}
      onClose={countryOpen ? () => setCountryHeight(null) : props.onClose}
      title={t(countryOpen ? "profile.country_label" : "profile.settings_title")}
      referenceLayout="settings"
      surface="profile-settings"
      sheetHeight={countryHeight ?? undefined}
      portalColorThemeId={colorThemeId}
    >
      {SHOW_COUNTRY_PICKER && props.open ? (
        <CompactCountryCarousel
          label={t("profile.country_label")}
          open={countryOpen}
          onOpen={setCountryHeight}
          unspecified={t("profile.country_unspecified")}
          searchLabel={t("profile.country_search")}
          noResults={t("common.not_found")}
          countries={countries}
          value={displayCountryPreference(
            props.settings.preferred_country,
            props.settings.preferred_country_manually_set,
            countryHint && countryHint.owner === owner ? countryHint.value : null,
          )}
          onSelect={(code) => {
            props.setSettings({
              ...props.settings,
              preferred_country: normalizePreferredCountry(code),
              preferred_country_manually_set: true,
            });
            setCountryHeight(null);
          }}
        />
      ) : null}
      {!countryOpen ? (
        <>
          <div className="efhc-profile-source-settings" data-profile-settings-compact="four">
            {SETTINGS.map(({ key, title }) => {
              const active = profileSettingActive(key, props.settings[key]);
              return (
                <div className="standalone-settings-row" key={key} data-setting-row={key}>
                  <span>{t(title)}</span>
                  <button
                    type="button"
                    className="standalone-setting-toggle"
                    data-efhc-ordinary-action="true"
                    data-setting={key}
                    data-active={active ? "true" : "false"}
                    aria-pressed={active}
                    onClick={() => props.setSettings({ ...props.settings, [key]: !props.settings[key] })}
                  >
                    <SettingsActionLabel>{t(active ? "common.on" : "common.off")}</SettingsActionLabel>
                  </button>
                </div>
              );
            })}
          </div>
          {notifications?.visible ? (
            <div className="efhc-profile-source-settings" data-profile-notification-settings="true">
              <div className="standalone-settings-row" data-setting-row="notifications">
                <span>{t("profile.notifications")}</span>
                <button type="button" className="standalone-setting-toggle"
                  data-efhc-ordinary-action="true" data-setting="notifications"
                  data-active={notifications.preference ? String(notifications.preference.enabled) : undefined}
                  aria-pressed={notifications.preference?.enabled}
                  aria-busy={notifications.pending}
                  disabled={!notifications.canWrite}
                  onClick={notifications.toggle}
                >
                  <SettingsActionLabel>{notifications.preference
                    ? t(notifications.preference.enabled ? "common.on" : "common.off") : "—"}</SettingsActionLabel>
                </button>
              </div>
              {notifications.errorKey ? <small role="status" data-user-feedback-kind="error">
                {t(notifications.errorKey)}
              </small> : null}
            </div>
          ) : null}
          <PwaMaintenanceSection />
        </>
      ) : null}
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
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-surface="profile-settings"]
        .efhc-reference-settings-dialog .efhc-profile-source-settings > .standalone-settings-row {
          display: grid;
          grid-template-columns: minmax(0, 1fr) var(--efhc-profile-tab-column);
          align-items: center;
          padding-block: .55rem;
          border-bottom: 1px solid rgba(var(--efhc-ct-accent-rgb), .19);
        }
        [data-modal-surface="profile-settings"] .standalone-settings-row > span {
          min-width: 0;
          white-space: nowrap;
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-surface="profile-settings"]
        .efhc-reference-settings-dialog [data-profile-settings-maintenance] .efhc-profile-source-settings > .standalone-settings-row {
          border-bottom-color: transparent;
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-surface="profile-settings"]
        .efhc-reference-settings-dialog .efhc-profile-source-settings .standalone-setting-toggle {
          box-sizing: border-box;
          display: grid;
          place-items: center;
          width: 100%;
          min-width: 0;
          min-height: var(--efhc-profile-tab-height);
          height: var(--efhc-profile-tab-height);
          padding: var(--efhc-profile-tab-padding);
          border-radius: var(--efhc-profile-tab-radius);
          font-family: inherit;
          font-size: var(--efhc-profile-tab-font);
          font-weight: 900;
          line-height: 1.15;
          white-space: nowrap;
        }
        [data-modal-surface="profile-settings"] [data-settings-action-label] {
          display: block;
          width: 100%;
          min-width: 0;
          text-align: center;
          white-space: nowrap;
        }
        .efhc-user-direct-deposit-portal[data-color-theme-id][data-modal-reference-layout="settings"]
        .efhc-reference-settings-dialog button:focus-visible {
          outline: 2px solid var(--efhc-ct-accent);
          outline-offset: 2px;
        }
        /* This sheet alone scrolls. Do not collapse the controls using a second
           height cap from Telegram's initial/transition viewport. */
        [data-modal-surface="profile-settings"] > .efhc-reference-settings-dialog {
          max-height: min(700px, calc(100vh - 24px)) !important;
          overflow-y: auto !important;
          overscroll-behavior: contain;
          touch-action: pan-y;
        }
        @supports (height: 100dvh) {
          [data-modal-surface="profile-settings"] > .efhc-reference-settings-dialog {
            max-height: min(700px, calc(100dvh - 24px)) !important;
          }
        }
        [data-modal-surface="profile-settings"] > .efhc-reference-settings-dialog > .efhc-modal-body {
          display: block;
          flex: 0 0 auto;
          min-height: auto;
          max-height: none !important;
          overflow: visible !important;
          -webkit-overflow-scrolling: auto;
        }
        [data-modal-surface="profile-settings"] > .efhc-reference-settings-dialog:has([data-country-page]) {
          display: flex;
          flex-direction: column;
          box-sizing: border-box;
          height: var(--efhc-modal-sheet-height) !important;
          overflow: hidden !important;
        }
        [data-modal-surface="profile-settings"] > .efhc-reference-settings-dialog > .efhc-modal-body:has(> [data-country-page]) {
          display: flex;
          flex: 1 1 0;
          min-height: 0;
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
