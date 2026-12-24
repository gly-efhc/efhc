import React from "react";
import { ICON_FALLBACK, normalizeAvatarHttpsUrl, resolveAvatar, type ResolvedAvatar } from "../../lib/avatarPreference";
import type { RankAvatar } from "../../services/ranks.service";
import { UnifiedAvatar } from "./UnifiedAvatar";

function displayValue(value?: RankAvatar): ResolvedAvatar {
  if (value?.kind === "photo") {
    const src = normalizeAvatarHttpsUrl(value.src);
    if (src) return { kind: "image", src, key: "rank:" + src, fit: "photo", fallback: "EI-07", crop: value.crop ?? undefined };
  }
  return value?.kind === "system"
    ? resolveAvatar({ schemaVersion: 1, fallbackIcon: "EI-07", selection: { kind: "system", systemId: value.system_id } }, [])
    : ICON_FALLBACK;
}

export function RankAvatarVisual({ avatar }: { avatar?: RankAvatar }) {
  return <span className="efhc-rank-avatar" aria-hidden="true" style={{ display: "inline-grid", placeItems: "center", flex: "0 0 24px", width: 24, height: 24, maxWidth: 24, maxHeight: 24, overflow: "hidden", borderRadius: "50%" }}><UnifiedAvatar value={displayValue(avatar)} size={24} /></span>;
}

// Reuse the same display-only projection in the Admin selected-user card.
export { displayValue as resolveDisplayAvatar };
