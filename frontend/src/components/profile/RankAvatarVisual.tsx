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
  return <span className="efhc-rank-avatar" aria-hidden="true"><UnifiedAvatar value={displayValue(avatar)} size={24} fillPhoto /></span>;
}
