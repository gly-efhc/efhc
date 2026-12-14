import React, { useEffect, useRef, useState } from "react";
import { useT } from "../../hooks/useT";
import { useAvatarPreference } from "../../queries/useAvatarPreference";
import {
  AVATAR_ICON_IDS, DEFAULT_AVATAR_CROP, normalizeAvatarHttpsUrl,
  type AvatarPreference, type AvatarIcon, type AvatarCrop,
} from "../../lib/avatarPreference";
import { EnergyVariantIcon } from "../icons/EnergyVariantIcon";
import { ProfileUsernameEditor } from "./ProfileUsernameEditor";
import { UnifiedAvatar } from "./UnifiedAvatar";

function CropControls({ value, disabled, onChange }: {
  value: AvatarCrop; disabled: boolean; onChange: (value: AvatarCrop) => void;
}) {
  const t = useT();
  const fields = [
    { key: "zoom", label: t("profile.avatar_crop_zoom"), min: 100, max: 300 },
    { key: "x", label: t("profile.avatar_crop_horizontal"), min: 0, max: 100 },
    { key: "y", label: t("profile.avatar_crop_vertical"), min: 0, max: 100 },
  ] as const;
  return <div className="efhc-avatar-crop-controls">
    {fields.map(({ key, label, min, max }) => (
      <label className="efhc-avatar-crop-row" key={key}>
        <span>{label}</span>
        <input type="range" min={min} max={max} step={1} value={value[key]}
          aria-label={label} disabled={disabled}
          onChange={(event) => onChange({ ...value, [key]: Number(event.target.value) })} />
        <output>{value[key]}%</output>
      </label>
    ))}
  </div>;
}

export function AvatarPreferenceEditor() {
  const t = useT();
  const { owner, preferenceQuery, sourcesQuery, avatar, save } = useAvatarPreference();
  const envelope = preferenceQuery.data;
  const [draftUrl, setDraftUrl] = useState("");
  const [previewStatus, setPreviewStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [validatedUrl, setValidatedUrl] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [currentCrop, setCurrentCrop] = useState<AvatarCrop | null>(null);
  const [urlCrop, setUrlCrop] = useState<AvatarCrop>(DEFAULT_AVATAR_CROP);
  const checkGeneration = useRef(0);
  const activeOwner = useRef(owner);
  const hydratedOwner = useRef("");
  activeOwner.current = owner;
  const checkedImage = useRef<HTMLImageElement | null>(null);
  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => {
    checkGeneration.current += 1;
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (checkedImage.current) { checkedImage.current.onload = null; checkedImage.current.onerror = null; }
  }, []);
  useEffect(() => {
    setDraftUrl(""); setPreviewStatus("idle"); setValidatedUrl(null); setMessage("");
    setCurrentCrop(null); setUrlCrop(DEFAULT_AVATAR_CROP);
    checkGeneration.current += 1;
    hydratedOwner.current = "";
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (checkedImage.current) { checkedImage.current.onload = null; checkedImage.current.onerror = null; checkedImage.current.removeAttribute("src"); }
  }, [owner]);
  useEffect(() => {
    if (!owner || !envelope || hydratedOwner.current === owner) return;
    hydratedOwner.current = owner;
    if (envelope.preference.selection.kind === "url") {
      setDraftUrl(envelope.preference.selection.url);
    }
  }, [owner, envelope]);

  useEffect(() => { setCurrentCrop(null); }, [owner, envelope?.revision]);

  function editUrl(value: string) {
    checkGeneration.current += 1;
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (checkedImage.current) { checkedImage.current.onload = null; checkedImage.current.onerror = null; }
    setDraftUrl(value); setPreviewStatus("idle"); setValidatedUrl(null); setMessage("");
    setUrlCrop(DEFAULT_AVATAR_CROP);
  }
  function preview() {
    const url = normalizeAvatarHttpsUrl(draftUrl);
    if (!url) { setPreviewStatus("error"); setMessage(t("profile.avatar_url_invalid")); return; }
    const generation = ++checkGeneration.current;
    setPreviewStatus("loading"); setValidatedUrl(null); setMessage("");
    const img = new Image(); checkedImage.current = img; img.referrerPolicy = "no-referrer";
    const finish = (ok: boolean) => {
      if (generation !== checkGeneration.current) return;
      if (previewTimer.current) clearTimeout(previewTimer.current);
      img.onload = null; img.onerror = null;
      setPreviewStatus(ok ? "ready" : "error"); setValidatedUrl(ok ? url : null);
      if (!ok) setMessage(t("profile.avatar_url_unavailable"));
    };
    img.onload = () => finish(img.naturalWidth > 0 && img.naturalHeight > 0);
    img.onerror = () => finish(false);
    previewTimer.current = setTimeout(() => finish(false), 10_000);
    img.src = url;
  }
  async function persist(preference: AvatarPreference, clearUrlAfterSave = false) {
    if (!envelope || !owner) return;
    setMessage("");
    try {
      const ownerAtStart = owner;
      await save.mutateAsync({ preference, expectedRevision: envelope.revision, ownerAtStart });
      if (activeOwner.current === ownerAtStart) {
        if (clearUrlAfterSave) editUrl("");
        setMessage(t("profile.avatar_saved"));
      }
    } catch {
      if (activeOwner.current === owner) setMessage(t("profile.avatar_save_failed"));
    }
  }
  function chooseIcon(icon: AvatarIcon) {
    if (!envelope) return;
    const pref = envelope.preference;
    // One picker owns both the primary icon and the image-error fallback.
    void persist({ ...pref, selection: { kind: "icon" }, fallbackIcon: icon });
  }
  const active = envelope?.preference;
  const photoSelection = active?.selection.kind === "provider" || active?.selection.kind === "url" ? active.selection : null;
  const savedCrop = photoSelection?.crop ?? DEFAULT_AVATAR_CROP;
  const crop = currentCrop ?? savedCrop;
  const cropChanged = crop.x !== savedCrop.x || crop.y !== savedCrop.y || crop.zoom !== savedCrop.zoom;
  const currentPhoto = avatar.kind === "image" && avatar.fit === "photo" && photoSelection !== null;
  const availablePhotos = (sourcesQuery.data?.items ?? []).filter(
    (source) => source.status === "available" && Boolean(source.avatarUrl),
  );
  const canSaveUrl = Boolean(validatedUrl && validatedUrl === normalizeAvatarHttpsUrl(draftUrl) && previewStatus === "ready" && !save.isPending);
  return (
    <div className="efhc-profile-avatar-editor" data-avatar-preference="global-id-server">
      <div className="efhc-profile-avatar-current" data-current-avatar-preview="true">
        <UnifiedAvatar value={avatar} size={64} alt={t("profile.avatar_preview")} />
      </div>
      {owner ? <ProfileUsernameEditor key={owner} /> : null}
      {currentPhoto && avatar.kind === "image" && active && photoSelection && !(previewStatus === "ready" && validatedUrl) ? (
        <div className="efhc-profile-avatar-settings-group">
          {cropChanged ? <div className="efhc-profile-avatar-current">
            <UnifiedAvatar value={{ ...avatar, crop }} size={80} alt={t("profile.avatar_preview")} />
          </div> : null}
          <CropControls value={crop} disabled={save.isPending} onChange={setCurrentCrop} />
          <div className="efhc-profile-avatar-url-actions">
            <button type="button" disabled={!cropChanged || save.isPending}
              onClick={() => void persist({ ...active, selection: { ...photoSelection, crop } })}>{t("profile.avatar_save")}</button>
          </div>
        </div>
      ) : null}
      {!owner || preferenceQuery.isError || !envelope ? <div aria-live="polite" className="text-xs text-[color:var(--tg-hint)]"
        data-user-feedback-kind={!owner ? "neutral" : preferenceQuery.isError ? "error" : !envelope ? "neutral" : undefined}>
        {owner && preferenceQuery.isError ? t("profile.avatar_save_failed") : null}
        {owner && !envelope && !preferenceQuery.isError ? t("profile.avatar_loading") : null}
        {!owner ? t("profile.avatar_login_required") : null}
      </div> : null}
      {availablePhotos.length > 0 ? <div className="efhc-profile-avatar-settings-group" role="group" aria-label={t("profile.avatar_linked_accounts")}>
        <div className="efhc-profile-avatar-settings-label">{t("profile.avatar_linked_accounts")}</div>
        <div className="efhc-profile-avatar-social-grid">
        {availablePhotos.map((source) => (
          <button key={source.identityId} type="button" className="efhc-profile-avatar-social"
            aria-pressed={active?.selection.kind === "provider" && active.selection.identityId === source.identityId}
            disabled={!envelope || save.isPending || (source.status !== "available" && !(active?.selection.kind === "provider" && active.selection.identityId === source.identityId))}
            onClick={() => active && void persist({ ...active, selection: { kind: "provider", identityId: source.identityId } })}>
            {source.avatarUrl && source.status === "available" ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={source.avatarUrl} alt="" referrerPolicy="no-referrer" />
            ) : <span aria-hidden="true">—</span>}
            <span>{source.label}</span>
          </button>
        ))}
        </div>
      </div> : null}
      <div className="efhc-profile-avatar-settings-group">
        <div className="efhc-profile-avatar-settings-label">{t("profile.avatar_energy_presets")}</div>
        <div className="efhc-profile-avatar-preset-grid" role="group" aria-label={t("profile.avatar_energy_presets")}>
          {AVATAR_ICON_IDS.map((icon) => <button key={icon} type="button" className="efhc-profile-avatar-preset" aria-label={t("profile.avatar_restore_default")}
            aria-pressed={active?.selection.kind === "icon" && active.fallbackIcon === icon}
            disabled={!envelope || save.isPending || active?.selection.kind === "icon"} onClick={() => chooseIcon(icon)}>
            <EnergyVariantIcon variant={icon} size={26} />
            <span>{t("profile.avatar_restore_default")}</span>
          </button>)}
        </div>

      </div>
      <div className="efhc-profile-avatar-settings-group">
        <label className="efhc-profile-avatar-settings-label" htmlFor="efhc-avatar-external-url">{t("profile.avatar_url_heading")}</label>
        <input id="efhc-avatar-external-url" className="efhc-profile-avatar-url-input" type="url"
          value={draftUrl} autoComplete="off" maxLength={2048} disabled={save.isPending || !envelope}
          onChange={(e) => editUrl(e.target.value)} placeholder="https://" />
        <div className="efhc-profile-avatar-url-actions">
          <button type="button" onClick={preview} disabled={!envelope || save.isPending || previewStatus === "loading"}>{t("profile.avatar_preview")}</button>
          <button type="button" disabled={!canSaveUrl} onClick={() => active && validatedUrl && void persist({ ...active, selection: { kind: "url", url: validatedUrl, crop: urlCrop } })}>{t("profile.avatar_save")}</button>
          <button type="button" disabled={!active || active.selection.kind !== "url" || save.isPending} onClick={() => active && void persist({ ...active, selection: { kind: "icon" } }, true)}>{t("profile.avatar_remove_url")}</button>
        </div>
        {previewStatus === "ready" && validatedUrl ? (
          <div className="efhc-profile-avatar-settings-group">
            <div className="efhc-profile-avatar-current">
              <div className="efhc-profile-avatar-url-preview">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={validatedUrl} alt={t("profile.avatar_preview")} referrerPolicy="no-referrer"
                  style={{ width: "100%", height: "100%", objectFit: "cover",
                    objectPosition: `${urlCrop.x}% ${urlCrop.y}%`,
                    transformOrigin: `${urlCrop.x}% ${urlCrop.y}%`,
                    transform: `scale(${urlCrop.zoom / 100})` }}
                  onError={() => { setValidatedUrl(null); setPreviewStatus("error"); }} />
              </div>
            </div>
            <CropControls value={urlCrop} disabled={save.isPending} onChange={setUrlCrop} />
          </div>
        ) : null}
        <div aria-live="polite" className="text-xs" data-user-feedback-kind={message ? "neutral" : undefined}>{message}</div>
      </div>
    </div>
  );
}
