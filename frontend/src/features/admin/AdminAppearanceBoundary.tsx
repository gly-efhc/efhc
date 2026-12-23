import React, { useContext, useMemo } from "react";
import { InterfaceCustomizationContext } from "../../components/interface-settings/InterfaceCustomizationProvider";
import { normalizeColorThemeId } from "../../lib/colorThemeRegistry";
import { normalizeGlobalThemeId } from "../../lib/globalThemeRegistry";
import type { UserSettings } from "../../lib/settings";

const noop = () => undefined;
const noSurface = () => noop;

/** A read-only projection for Admin, without changing the frozen USER editor. */
export function AdminAppearanceBoundary({
  active, settings, children,
}: React.PropsWithChildren<{ active: boolean; settings: UserSettings }>) {
  const shared = useContext(InterfaceCustomizationContext);
  const value = useMemo<typeof shared>(() => active ? {
    ...shared,
    mode: "idle",
    effective: shared.saved,
    colorThemeId: normalizeColorThemeId(settings.color_theme_id),
    globalThemeId: normalizeGlobalThemeId(settings.global_theme_id),
    mutationBlocked: false,
    buttonVisible: false,
    activeGroups: [],
    enter: noop,
    save: noop,
    next: noop,
    previous: noop,
    nextGlobalTheme: noop,
    previousGlobalTheme: noop,
    selectGlobalTheme: noop,
    selectIndividualVariant: noop,
    revealButton: noop,
    isGroupActive: () => false,
    registerSurface: noSurface,
    blockNonCustomizationInteraction: noop,
  } : shared, [active, shared, settings.color_theme_id, settings.global_theme_id]);

  return (
    <InterfaceCustomizationContext.Provider value={value}>
      {children}
    </InterfaceCustomizationContext.Provider>
  );
}
