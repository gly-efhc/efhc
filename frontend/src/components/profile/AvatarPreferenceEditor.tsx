import { tutorialProfileSaved } from "../../features/tutorial/tutorial-state";
import React, { useEffect, useRef, useState } from "react";
import { useT } from "../../hooks/useT";
import { useAvatarPreference } from "../../queries/useAvatarPreference";
import {
  DEFAULT_AVATAR_CROP, avatarCropStyle, normalizeAvatarHttpsUrl, resolveAvatar,
  type AvatarPreference, type AvatarCrop,
} from "../../lib/avatarPreference";
import { getAvailableSystemProfileAvatars } from "../../lib/profileAvatar";
import { UnifiedAvatar } from "./UnifiedAvatar";

type Point = { x: number; y: number };
const bounded = (value: number, min: number, max: number) =>
  Math.round(Math.max(min, Math.min(max, value)));

function AvatarCropPreview({ value, disabled, onChange, onCommit, children }: {
  value: AvatarCrop; disabled: boolean; onChange: (crop: AvatarCrop) => void;
  onCommit: (crop: AvatarCrop) => void; children: React.ReactNode;
}) {
  const pointers = useRef(new Map<number, Point>());
  const start = useRef<AvatarCrop | null>(null);
  const draft = useRef(value);
  const baseline = useRef<{ crop: AvatarCrop; center: Point; distance: number } | null>(null);
  if (pointers.current.size === 0) draft.current = value;
  function geometry() {
    const points = [...pointers.current.values()];
    const a = points[0], b = points[1];
    return b ? { center: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
      distance: Math.hypot(a.x - b.x, a.y - b.y) } :
      { center: a, distance: 0 };
  }
  function rebase() {
    baseline.current = { crop: draft.current, ...geometry() };
  }
  function cancel() {
    if (start.current) onChange(start.current);
    pointers.current.clear(); baseline.current = null; start.current = null;
  }
  return <div className="efhc-avatar-preview-frame" data-avatar-gesture="true" data-no-modal-drag="true"
    onPointerDown={(event) => {
      if (disabled || (event.pointerType === "mouse" && event.button !== 0) ||
        pointers.current.size >= 2) return;
      const img = event.currentTarget.querySelector("img");
      if (!img || !img.complete || !img.naturalWidth || !img.naturalHeight) return;
      event.preventDefault();
      event.stopPropagation();
      if (pointers.current.size === 0) { start.current = value; draft.current = value; }
      event.currentTarget.setPointerCapture(event.pointerId);
      pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
      rebase();
    }}
    onPointerMove={(event) => {
      if (!pointers.current.has(event.pointerId) || !baseline.current) return;
      if (disabled) { cancel(); return; }
      event.preventDefault();
      event.stopPropagation();
      pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
      const from = baseline.current, now = geometry();
      const img = event.currentTarget.querySelector("img");
      const width = event.currentTarget.clientWidth, height = event.currentTarget.clientHeight;
      if (!img || !img.naturalWidth || !img.naturalHeight || !width || !height) return;
      const zoom = from.distance > 0 && now.distance > 0
        ? bounded(from.crop.zoom * now.distance / from.distance, 100, 300) : from.crop.zoom;
      const cover = Math.max(width / img.naturalWidth, height / img.naturalHeight);
      const overflowX = Math.max(0, img.naturalWidth * cover * zoom / 100 - width);
      const overflowY = Math.max(0, img.naturalHeight * cover * zoom / 100 - height);
      const next = {
        zoom,
        x: overflowX > 0 ? bounded(from.crop.x - (now.center.x - from.center.x) * 100 / overflowX, 0, 100) : from.crop.x,
        y: overflowY > 0 ? bounded(from.crop.y - (now.center.y - from.center.y) * 100 / overflowY, 0, 100) : from.crop.y,
      };
      draft.current = next; onChange(next);
    }}
    onPointerUp={(event) => {
      if (!pointers.current.delete(event.pointerId)) return;
      if (pointers.current.size) { rebase(); return; }
      const initial = start.current, next = draft.current;
      start.current = null; baseline.current = null;
      if (initial && !disabled && (initial.x !== next.x || initial.y !== next.y || initial.zoom !== next.zoom)) onCommit(next);
    }}
    onPointerCancel={(event) => { if (pointers.current.has(event.pointerId)) cancel(); }}
    onLostPointerCapture={(event) => { if (pointers.current.has(event.pointerId)) cancel(); }}
  >{children}</div>;
}

function CropControls({ value, disabled, onChange, onCommit }: {
  value: AvatarCrop; disabled: boolean; onChange: (value: AvatarCrop) => void;
  onCommit: (value: AvatarCrop) => void;
}) {
  const t = useT();
  const pending = useRef<AvatarCrop | null>(null);
  function commit() {
    if (!pending.current || disabled) return;
    const next = pending.current; pending.current = null; onCommit(next);
  }
  return <div className="efhc-avatar-crop-controls">
    <label className="efhc-avatar-crop-row">
      <span>{t("profile.avatar_crop_zoom")}</span>
      <input type="range" min={100} max={300} step={1} value={value.zoom}
        aria-label={t("profile.avatar_crop_zoom")} disabled={disabled}
        onChange={(event) => {
          const next = { ...value, zoom: Number(event.target.value) };
          pending.current = next; onChange(next);
        }}
        onPointerUp={commit} onKeyUp={commit} onBlur={commit}
        onPointerCancel={() => { pending.current = null; }} />
      <output>{value.zoom}%</output>
    </label>
  </div>;
}

export function AvatarPreferenceEditor() {
  const t = useT();
  const { owner, preferenceQuery, sourcesQuery, avatar, save } = useAvatarPreference(true);
  const envelope = preferenceQuery.data;
  const active = envelope?.preference;
  const savedUrl = active?.selection.kind === "url" ? active.selection : envelope?.savedUrl ?? null;
  const [draftUrl, setDraftUrl] = useState("");
  const [previewStatus, setPreviewStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [validatedUrl, setValidatedUrl] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [savedNotice, setSavedNotice] = useState(0);
  const [currentCrop, setCurrentCrop] = useState<AvatarCrop | null>(null);
  const [urlCrop, setUrlCrop] = useState<AvatarCrop>(DEFAULT_AVATAR_CROP);
  const saving = useRef(false);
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
    setCurrentCrop(null); setUrlCrop(DEFAULT_AVATAR_CROP); setSavedNotice(0);
    checkGeneration.current += 1;
    hydratedOwner.current = "";
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (checkedImage.current) { checkedImage.current.onload = null; checkedImage.current.onerror = null; checkedImage.current.removeAttribute("src"); }
  }, [owner]);
  useEffect(() => {
    if (!owner || !envelope || hydratedOwner.current === owner) return;
    hydratedOwner.current = owner;
    const stored = envelope.preference.selection.kind === "url" ? envelope.preference.selection : envelope.savedUrl;
    if (stored) {
      setDraftUrl(stored.url);
      setUrlCrop(stored.crop ?? DEFAULT_AVATAR_CROP);
    }
  }, [owner, envelope]);

  useEffect(() => { setCurrentCrop(null); }, [owner, envelope?.revision]);
  useEffect(() => {
    if (!savedNotice) return;
    const timeout = window.setTimeout(() => setSavedNotice(0), 2000);
    return () => window.clearTimeout(timeout);
  }, [savedNotice, owner]);

  function editUrl(value: string) {
    setSavedNotice(0);
    checkGeneration.current += 1;
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (checkedImage.current) { checkedImage.current.onload = null; checkedImage.current.onerror = null; }
    setDraftUrl(value); setPreviewStatus("idle"); setValidatedUrl(null); setMessage("");
    setUrlCrop(savedUrl && normalizeAvatarHttpsUrl(value) === savedUrl.url
      ? savedUrl.crop ?? DEFAULT_AVATAR_CROP : DEFAULT_AVATAR_CROP);
  }
  function preview() {
    setSavedNotice(0);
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
    if (!envelope || !owner || activeOwner.current !== owner || saving.current) return false;
    saving.current = true;
    const ownerAtStart = owner;
    setMessage(""); setSavedNotice(0);
    try {
      const stored = await save.mutateAsync({ preference, expectedRevision: envelope.revision, ownerAtStart, removeSavedUrl: clearUrlAfterSave });
      if (activeOwner.current === ownerAtStart) {
        if (clearUrlAfterSave) editUrl("");
        else {
          checkGeneration.current += 1; setPreviewStatus("idle"); setValidatedUrl(null);
          if (stored.preference.selection.kind === "url") {
            setDraftUrl(stored.preference.selection.url);
            setUrlCrop(stored.preference.selection.crop ?? DEFAULT_AVATAR_CROP);
          }
        }
        setSavedNotice((previous) => previous + 1);
        tutorialProfileSaved("photo");
      }
      return true;
    } catch {
      if (activeOwner.current === ownerAtStart) { setMessage(t("profile.avatar_save_failed")); setCurrentCrop(null); }
      return false;
    } finally { saving.current = false; }
  }
  const photoSelection = active?.selection.kind === "provider" || active?.selection.kind === "url" ? active.selection : null;
  const savedCrop = photoSelection?.crop ?? DEFAULT_AVATAR_CROP;
  const crop = currentCrop ?? savedCrop;
  const cropChanged = crop.x !== savedCrop.x || crop.y !== savedCrop.y || crop.zoom !== savedCrop.zoom;
  const currentPhoto = avatar.kind === "image" && avatar.fit === "photo" && photoSelection !== null;
  function commitCurrentCrop(next: AvatarCrop) {
    if (!active || !photoSelection || save.isPending || saving.current) return;
    if (next.x === savedCrop.x && next.y === savedCrop.y && next.zoom === savedCrop.zoom) return;
    void persist({ ...active, selection: { ...photoSelection, crop: next } });
  }
  const availablePhotos = (sourcesQuery.data?.items ?? []).filter(
    (source) => source.status === "available" && Boolean(source.avatarUrl),
  );
  const urlPreview = previewStatus === "ready" ? validatedUrl : null;
  const canSaveUrl = Boolean(urlPreview && urlPreview === normalizeAvatarHttpsUrl(draftUrl) && !save.isPending);
  return (
    <div className="efhc-profile-avatar-editor" data-avatar-preference="global-id-server">
      <div className="efhc-profile-avatar-current" data-current-avatar-preview="true"
        onContextMenu={(event) => event.preventDefault()} onDragStart={(event) => event.preventDefault()}>
        {urlPreview ? (
          <AvatarCropPreview key={owner + ":url:" + urlPreview} value={urlCrop} disabled={save.isPending}
            onChange={setUrlCrop} onCommit={setUrlCrop}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img data-avatar-url-preview="true" src={urlPreview} alt={t("profile.avatar_preview")}
              referrerPolicy="no-referrer" draggable={false}
              style={{ display: "block", width: "100%", height: "100%", objectFit: "cover",
                ...avatarCropStyle(urlCrop) }}
              onError={() => { setValidatedUrl(null); setPreviewStatus("error"); setMessage(t("profile.avatar_url_unavailable")); }} />
          </AvatarCropPreview>
        ) : currentPhoto && avatar.kind === "image" ? (
          <AvatarCropPreview key={owner + ":" + avatar.key} value={crop} disabled={save.isPending}
            onChange={setCurrentCrop} onCommit={commitCurrentCrop}>
            <UnifiedAvatar value={cropChanged ? { ...avatar, crop } : avatar} size={64} fillPhoto alt={t("profile.avatar_preview")} />
          </AvatarCropPreview>
        ) : <div className="efhc-avatar-preview-frame">
          <UnifiedAvatar value={avatar} size={64} fillPhoto alt={t("profile.avatar_preview")} />
        </div>}
      </div>
      {currentPhoto && avatar.kind === "image" && active && photoSelection && !urlPreview ? (
        <div className="efhc-profile-avatar-settings-group">
          <CropControls value={crop} disabled={save.isPending} onChange={setCurrentCrop} onCommit={commitCurrentCrop} />
        </div>
      ) : null}
      {!owner || preferenceQuery.isError || !envelope ? <div aria-live="polite" className="text-xs text-[color:var(--tg-hint)]"
        data-user-feedback-kind={!owner ? "neutral" : preferenceQuery.isError ? "error" : !envelope ? "neutral" : undefined}>
        {owner && preferenceQuery.isError ? t("profile.avatar_save_failed") : null}
        {owner && !envelope && !preferenceQuery.isError ? t("profile.avatar_loading") : null}
        {!owner ? t("profile.avatar_login_required") : null}
      </div> : null}
      <div className="efhc-profile-avatar-settings-group" role="group" aria-label={t("profile.edit_profile_photo")}>
        <div className="efhc-avatar-choice-strip"
          onContextMenu={(event) => event.preventDefault()} onDragStart={(event) => event.preventDefault()}>
          {getAvailableSystemProfileAvatars().map((slot) => {
            const selected = active?.selection.kind === "system" && active.selection.systemId === slot.id
              || active?.selection.kind === "icon" && slot.id === "avatar-01";
            const label = slot.id === "avatar-01" ? "EFHC" : t("profile.avatar_energy_presets");
            return <button key={slot.id} type="button" className="efhc-avatar-choice" aria-label={label}
              title={label} aria-pressed={selected} disabled={!active || save.isPending || selected}
              onClick={() => active && void persist({ ...active, selection: { kind: "system", systemId: slot.id } })}>
              <UnifiedAvatar value={resolveAvatar({ schemaVersion: 1, fallbackIcon: "EI-07", selection: { kind: "system", systemId: slot.id } }, [])} size={48} fillPhoto />
            </button>;
          })}
          {availablePhotos.map((source) => (
            <button key={source.identityId} type="button" className="efhc-avatar-choice"
              title={source.label} aria-label={source.label}
              aria-pressed={active?.selection.kind === "provider" && active.selection.identityId === source.identityId}
              disabled={!envelope || save.isPending || (active?.selection.kind === "provider" && active.selection.identityId === source.identityId)}
              onClick={() => active && void persist({ ...active, selection: { kind: "provider", identityId: source.identityId } })}>
              <UnifiedAvatar value={resolveAvatar({ schemaVersion: 1, fallbackIcon: "EI-07", selection: { kind: "provider", identityId: source.identityId } }, [source])} size={48} fillPhoto />
            </button>
          ))}
          {savedUrl && active ? <button type="button" className="efhc-avatar-choice"
            data-avatar-saved-url="true" title={t("profile.avatar_url_heading")} aria-label={t("profile.avatar_url_heading")}
            aria-pressed={active.selection.kind === "url"} disabled={save.isPending || active.selection.kind === "url"}
            onClick={() => void persist({ ...active, selection: savedUrl })}>
            <UnifiedAvatar value={resolveAvatar({ ...active, selection: savedUrl }, [])} size={48} fillPhoto />
          </button> : null}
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
          <button type="button" disabled={!active || !savedUrl || save.isPending} onClick={() => active && void persist({ ...active, selection: active.selection.kind === "url" ? { kind: "system", systemId: "avatar-01" } : active.selection }, true)}>{t("profile.avatar_remove_url")}</button>
        </div>
        {urlPreview ? <CropControls value={urlCrop} disabled={save.isPending} onChange={setUrlCrop} onCommit={setUrlCrop} /> : null}
        <span role="status" className="efhc-avatar-saved-notice">{savedNotice && !message ? t("profile.avatar_saved") : null}</span>
        <div aria-live="polite" className="text-xs" data-user-feedback-kind={message ? "neutral" : undefined}>{message}</div>
      </div>
    </div>
  );
}
