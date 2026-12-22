import { useInterfaceVariantSurface } from "../../hooks/useInterfaceVariantSurface";
import React, { useContext, useState } from "react";

import { LayoutContext } from "../../components/Layout";
import { ReferralRoster } from "../../components/referrals/ReferralRoster";
import { Button } from "../../components/ui/Button";
import { GamePageShell } from "../../components/ui/GameShell";
import { useT } from "../../hooks/useT";
import { hapticSelection } from "../../lib/telegram";
import { useReferralStats } from "../../queries/useReferrals";
import type { ReferralTab } from "../../services/referrals.service";

export default function MyReferralsPage() {
  const t = useT();
  const ctx = useContext(LayoutContext);
  const statsQ = useReferralStats();
  const surface = useInterfaceVariantSurface<HTMLDivElement>("RM");
  const tabsSurface = useInterfaceVariantSurface<HTMLDivElement>("RT");
  const [tab, setTab] = useState<ReferralTab>("active");
  const stats = statsQ.data;

  const selectTab = (next: ReferralTab) => {
    hapticSelection(ctx.settings.haptics_enabled);
    setTab(next);
  };

  return (
    <GamePageShell
      className="efhc-referrals-shell efhc-referrals-my-page"
      data-referrals-my-route="/referrals/my"
      ref={surface.ref}
      {...surface.handlers}
      data-rg={surface.variant}
    >
      <h1 className="efhc-subpage-centered-title">{t("referrals.my_referrals")}</h1>
      <div data-referrals-segments="active-inactive" data-referrals-list-mode="segmented-page" className="efhc-referrals-segment-surface">
        <div ref={tabsSurface.ref} {...tabsSurface.handlers}
          className="efhc-segmented efhc-panels-tabs efhc-referrals-tabs mb-3"
          data-pt={tabsSurface.variant} data-referrals-tab-template={tabsSurface.selection}>
          <Button
            variant={tab === "active" ? "primary" : "secondary"}
            data-referrals-tab-button="active" data-active={tab === "active" ? "true" : "false"}
            onClick={() => selectTab("active")}
          >
            {t("referrals.active")} ({stats?.active_referrals ?? 0})
          </Button>
          <Button
            variant={tab === "inactive" ? "primary" : "secondary"}
            data-referrals-tab-button="inactive" data-active={tab === "inactive" ? "true" : "false"}
            onClick={() => selectTab("inactive")}
          >
            {t("referrals.inactive")} ({stats?.inactive_referrals ?? 0})
          </Button>
        </div>
        <ReferralRoster tab={tab} />
      </div>
    </GamePageShell>
  );
}
