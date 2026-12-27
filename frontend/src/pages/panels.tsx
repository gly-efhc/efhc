// Guard marker: Panel activation needs at least 100 EFHCm.
import { fitMetricLabel } from "../components/ui/fitMetricLabel";
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/router";
import { Card } from "../components/ui/Card";
import { Button } from "../components/ui/Button";
import { publicApiErrorMessage } from "../lib/publicError";
import { ApiError } from "../lib/api";
import {
  usePanelActivation,
  usePanelsSummary,
} from "../queries/usePanels";
import { useTestTelegramConfirmation } from "../hooks/useTestTelegramConfirmation";
import { newIdempotencyKey } from "../lib/idempotency";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { useT } from "../hooks/useT";
import type { SyncSnapshot } from "../hooks/useSnapshot";
import { LayoutContext } from "../components/Layout";
import {
  GameHero,
  GamePageShell,
  GameStat,
  GameStatsGrid,
} from "../components/ui/GameShell";
import { cmp8, format8, fromScaledBigint, sumScaledDown } from "../lib/format";
import { exactD8, panelGenerationViewD8 } from "../lib/energyProjection";
import generationStyles from "../styles/panels-generation-breakdown.module.css";
import { telegramMainButtonSet } from "../lib/telegram";
import { useInterfaceCustomization } from
  "../hooks/useInterfaceCustomization";
import { useInterfaceVariantSurface } from
  "../hooks/useInterfaceVariantSurface";

const PANELS_ROUTE_STATIC_GUARD = {
  active: "/panels/active",
  archive: "/panels/archive",
  activate: "/panels/activate",
  portfolio: "/panels/portfolio",
} as const;

/** Only the mixed projection uses measured single-line amount text. */
function MixedPanelRate({ metric, value }: { metric: string; value: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    let frame = 0;
    let lastWidth = 0;
    let disposed = false;
    const fit = () => {
      frame = 0;
      const width = node.clientWidth;
      if (!width) return;
      lastWidth = width;
      node.style.removeProperty("font-size");
      const size = parseFloat(getComputedStyle(node).fontSize);
      const range = document.createRange();
      range.selectNodeContents(node);
      const textWidth = range.getBoundingClientRect().width;
      if (textWidth > width - 1 && size > 0) {
        node.style.fontSize = size * (width - 1) / textWidth + "px";
      }
    };
    const schedule = () => {
      if (!disposed && !frame) frame = requestAnimationFrame(fit);
    };
    const observer = typeof ResizeObserver === "undefined" ? undefined :
      new ResizeObserver(() => { if (node.clientWidth !== lastWidth) schedule(); });
    observer?.observe(node);
    window.addEventListener("resize", schedule);
    document.fonts?.addEventListener("loadingdone", schedule);
    schedule();
    return () => {
      disposed = true;
      observer?.disconnect();
      window.removeEventListener("resize", schedule);
      document.fonts?.removeEventListener("loadingdone", schedule);
      if (frame) cancelAnimationFrame(frame);
      node.style.removeProperty("font-size");
    };
  }, [value]);
  return <span ref={ref} className={generationStyles.rate} data-panel-metric={metric}>{value}</span>;
}

function groupCountLabel(count: number, lang: string, t: (key: string) => string) {
  const category = new Intl.PluralRules(lang).select(count);
  const key = category === "one" ? "panels.group_count_one" :
    category === "few" ? "panels.group_count_few" :
    category === "many" ? "panels.group_count_many" : "panels.group_count_other";
  return t(key).replace("{count}", String(count));
}

export default function PanelsPage(props: {
  snap: SyncSnapshot | null;
}) {
  const t = useT();
  const router = useRouter();
  const globalId = useAuthOwnerGlobalId();
  const customization = useInterfaceCustomization();
  const heroSurface = useInterfaceVariantSurface<HTMLElement>("PH");
  const activationSurface = useInterfaceVariantSurface<HTMLDivElement>("PA");
  const { confirm, toast, lang } = useContext(LayoutContext);
  const summaryQuery = usePanelsSummary();
  const activationMutation = usePanelActivation();

  const summary = summaryQuery.data || props.snap?.panels;
  const profile = props.snap?.profile;
  const meta = props.snap?.meta;
  const mainBalance = profile?.main_balance ?? "0";
  const bonusBalance = profile?.bonus_balance ?? "0";
  const totalActivationBalance = sumScaledDown(
    mainBalance,
    bonusBalance,
    8,
  );

  const continuation = props.snap?.generation_continuation;
  // The active count, two subtotals and total must share one confirmed
  // snapshot boundary; a separately refreshed count cannot change allocation.
  const activePanels = continuation
    ? props.snap?.panels.active_count ?? null
    : summary?.active_count ?? null;
  const genPerSecEffective = meta?.gen_per_sec_effective ?? null;
  const generationView = useMemo(() => {
    if (!profile) return null;
    return panelGenerationViewD8(activePanels ?? 0, profile.is_vip,
      exactD8(profile.gen_per_sec_base), exactD8(profile.gen_per_sec_vip), continuation,
    );
  }, [profile, activePanels, continuation]);
  const generationRows = generationView?.groups ?? [];
  const mixedContent = generationRows.length === 2;
  const generationLabel = t("panels.active_generation");
  const activeDisplay = activePanels ?? "—";
  const generationDisplay = generationView
    ? `${format8(fromScaledBigint(generationView.singleRate, 8))} kWh/s` : "—";
  const effectiveDisplay = genPerSecEffective === null ? "—" : `${format8(genPerSecEffective)} kWh/s`;
  const totalDisplay = effectiveDisplay;
  const mixedRows = mixedContent ? [
    ...generationRows.map(row => ({
      metric: row.tier.toLowerCase(),
      label: `${row.tier} · ${groupCountLabel(row.count, lang, t)}`,
      value: `${format8(fromScaledBigint(row.subtotal, 8))} kWh/s`,
    })),
    {
      metric: "total",
      label: `${t("panels.generation_total_short")} · ${groupCountLabel(activePanels ?? 0, lang, t)}`,
      value: effectiveDisplay,
    },
  ] : [];
  const generationTier = profile?.is_vip ? "VIP" : "BASE";
  const activating = activationMutation.isPending;
  const [pendingPurchaseKey, setPendingPurchaseKey] = useState<string | null>(null);
  const pendingPurchaseRef = useRef<string | null>(null);

  // Unknown transport outcome must never become a new paid activation.
  // The session key is scoped to the canonical owner, not the current UI view.
  const purchaseStorageKey = globalId ? `efhc:panel-purchase:pending:${String(globalId)}` : null;
  useEffect(() => {
    let saved: string | null = null;
    if (purchaseStorageKey && typeof window !== "undefined") {
      try {
        saved = window.sessionStorage.getItem(purchaseStorageKey);
      } catch {
        // Session storage may be unavailable in restricted webviews.
      }
    }
    pendingPurchaseRef.current = saved;
    setPendingPurchaseKey(saved);
  }, [purchaseStorageKey]);

  const recordPendingPurchase = (key: string | null) => {
    pendingPurchaseRef.current = key;
    setPendingPurchaseKey(key);
    if (!purchaseStorageKey || typeof window === "undefined") return;
    try {
      if (key) window.sessionStorage.setItem(purchaseStorageKey, key);
      else window.sessionStorage.removeItem(purchaseStorageKey);
    } catch {
      // Keep the in-memory key for the current page session.
    }
  };

  const canActivatePanel = useMemo(() => {
    return cmp8(totalActivationBalance, "100") >= 0;
  }, [totalActivationBalance]);

  const withConfirmation = useTestTelegramConfirmation(globalId,
    !customization.mutationBlocked && (canActivatePanel || Boolean(pendingPurchaseKey)),
    true,
  );

  const activatePanel = async () => {
    if (customization.mutationBlocked) return;
    if (activating || (!canActivatePanel && !pendingPurchaseKey) || !globalId) return;
    await withConfirmation(
      () => confirm("purchase", t("panels.activate_panel"), t("panels.subtitle_price_100"), t("panels.confirm_activate")),
      (eligible) => eligible,
      async (beforeSend, sameActor) => {
        // Retry a possibly committed purchase under the ORIGINAL key.
        const idk = pendingPurchaseRef.current ?? newIdempotencyKey();
        recordPendingPurchase(idk);
        try {
          if (beforeSend) await activationMutation.mutateAsync({ idempotencyKey: idk, beforeSend });
          else await activationMutation.mutateAsync(idk);
          if (!sameActor || sameActor()) {
            recordPendingPurchase(null);
            toast(t("panels.activate_ok"), "success");
          } else if (purchaseStorageKey) {
            try {
              if (window.sessionStorage.getItem(purchaseStorageKey) === idk) {
                window.sessionStorage.removeItem(purchaseStorageKey);
              }
            } catch { /* Safe retry uses the original key. */ }
          }
        } catch (error) {
          if (sameActor && !sameActor()) return;
          // Only definite client-side rejection can free the pending key.
          // Timeout, transport failure, 5xx and a malformed response cannot.
          if (error instanceof ApiError && [400, 403, 422].includes(error.status)) {
            recordPendingPurchase(null);
          }
          const message = publicApiErrorMessage(
            error,
            t,
            "panels.activate_failed",
          );
          toast(message, "error");
        }
      },
    );
  };

  // The in-page activation button is the only purchase entry on Panels.
  useEffect(() => {
    telegramMainButtonSet({ text: "", show: false });
  }, []);

  const rowLayout = heroSurface.variant === "PH-21" ? "flat" : heroSurface.variant === "PH-22" ? "framed" : undefined;
  const usesLegacyHero = heroSurface.variant !== "PH-01" && !rowLayout;
  return (
    <GamePageShell
      className={`efhc-panels-shell${usesLegacyHero ? " efhc-panels-page" : ""}`}
      id={usesLegacyHero ? "panelsPage" : undefined}
      data-ph={usesLegacyHero ? heroSurface.variant : undefined}
      data-pa={usesLegacyHero ? activationSurface.variant : undefined}
      data-panels-canon-scope="main-v866"
      data-panels-layout="activation-with-portfolio-entry"
      data-panels-route-active={PANELS_ROUTE_STATIC_GUARD.active}
      data-panels-route-archive={PANELS_ROUTE_STATIC_GUARD.archive}
      data-panels-route-activate={PANELS_ROUTE_STATIC_GUARD.activate}
      data-panels-route-portfolio={PANELS_ROUTE_STATIC_GUARD.portfolio}
    >
      {/* Match source PH anatomy; preserve the accepted PH-01 GameHero. */}
      {usesLegacyHero ? (
        <section
          ref={heroSurface.ref}
          {...heroSurface.handlers}
          className={`panels-hero efhc-panels-source-hero ${mixedContent ? generationStyles.mixedHero : ""}`}
          data-panels-generation-mode={mixedContent ? "mixed" : "single"}
          id="panelsHero"
          data-panels-hero-source="panelsHero"
          data-ph={heroSurface.variant}
        >
          <div className="panels-hero-head">
            <div className="min-w-0">
              <div className="panels-kicker">{t("panels.game_kicker")}</div>
              <h1 className="panels-page-title">{t("panels.title")}</h1>
            </div>
            {profile ? (
              <span className="panels-generation-tier" data-tier={profile.is_vip ? "vip" : "base"} aria-label={generationTier}>
                <span className="panels-generation-tier-dot" aria-hidden="true" />
                {generationTier}
              </span>
            ) : null}
          </div>
          <div className="panels-stats">
            {mixedContent ? mixedRows.map(row => (
              <div className="panels-stat" key={row.metric}>
                <div ref={fitMetricLabel} className="panels-stat-label">{row.label}</div>
                <div className="panels-stat-value panels-number">
                  <MixedPanelRate metric={row.metric} value={row.value} />
                </div>
              </div>
            )) : <>
            <div className="panels-stat">
              <div ref={fitMetricLabel} className="panels-stat-label">{t("panels.active_count")}</div>
              <div className="panels-stat-value panels-number">{activeDisplay}</div>
            </div>
            <div className="panels-stat">
              <div ref={fitMetricLabel} className="panels-stat-label">{generationLabel}</div>
              <div className="panels-stat-value panels-number">{generationDisplay}</div>
            </div>
            <div className="panels-stat">
              <div ref={fitMetricLabel} className="panels-stat-label">{t("panels.effective_rate")}</div>
              <div className="panels-stat-value panels-number">{totalDisplay}</div>
            </div>
            </>}
          </div>
        </section>
      ) : (
        <GameHero
          ref={heroSurface.ref}
          {...heroSurface.handlers}
          className={`efhc-panels-hero ${mixedContent ? generationStyles.mixedHero : ""}`}
          data-panels-generation-mode={mixedContent ? "mixed" : "single"}
          data-hero-row-layout={rowLayout}
          data-panels-hero-source="panelsHero"
          data-ph={heroSurface.variant}
          kicker={t("panels.game_kicker")}
          title={t("panels.title")}
          right={
            profile ? (
              <span
                className="efhc-panels-generation-tier"
                data-tier={profile.is_vip ? "vip" : "base"}
                aria-label={generationTier}
              >
                <span
                  className="efhc-panels-generation-tier_dot"
                  aria-hidden="true"
                />
                {generationTier}
              </span>
            ) : null
          }
        >
          <GameStatsGrid>
            {mixedContent ? mixedRows.map(row => (
              <GameStat key={row.metric} label={row.label}
                value={<MixedPanelRate metric={row.metric} value={row.value} />} />
            )) : <>
            <GameStat
              label={t("panels.active_count")}
              value={activeDisplay}
            />
            <GameStat
              label={generationLabel}
              value={generationDisplay}
            />
            <GameStat
              label={t("panels.effective_rate")}
              value={totalDisplay}
            />
            </>}
          </GameStatsGrid>
        </GameHero>
      )}

      <Card
        ref={activationSurface.ref}
        {...activationSurface.handlers}
        title={t("panels.activate_panel")}
        className="efhc-panels-activation-card"
        data-panels-activation-source="panels-activation-card"
        data-pa={activationSurface.variant}
        data-panels-mvp-activation="cycle-1556"
      >
        <div className="grid gap-3">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <div ref={fitMetricLabel} className="text-xs efhc-text-muted2">
                {t("panels.activation_price_100")}
              </div>
              <div className="font-semibold tabular-nums" data-tutorial-panel-price="true">100 EFHC</div>
            </div>
            <div>
              <div ref={fitMetricLabel} className="text-xs efhc-text-muted2">
                {t("panels.interactive_total_balance")}
              </div>
              <div className="font-semibold tabular-nums">
                {format8(totalActivationBalance)} EFHC
              </div>
            </div>
          </div>
          <div className="text-sm efhc-text-muted">
            {t("panels.activation_debit_order")}
          </div>
          <Button
            onClick={activatePanel}
            disabled={activating || (!canActivatePanel && !pendingPurchaseKey)}
            className="efhc-panels-activate efhc-theme03-cta"
            data-panel-activation-cta="100-efhc"
            data-panel-activation-debit="bonus-first-main-second"
            aria-label={t("panels.buy_panel")}
          >
            {activating ? t("common.loading") : t("panels.buy_panel")}
          </Button>
        </div>
      </Card>

      <Button
        type="button"
        className="w-full efhc-panels-portfolio-entry"
        variant="secondary"
        data-panels-portfolio-entrypoint="canonical"
        onClick={() => void router.push(PANELS_ROUTE_STATIC_GUARD.portfolio)}
      >
        {t("panels.my_panels")}
      </Button>
    </GamePageShell>
  );
}
