import React, { useContext, useMemo } from "react";
import { useRouter } from "next/router";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { Button } from "../components/ui/Button";
import {
  GameHero,
  GamePageShell,
  GameStat,
  GameStatsGrid,
} from "../components/ui/GameShell";
import { publicApiErrorMessage } from "../lib/publicError";
import { useTestTelegramConfirmation } from "../hooks/useTestTelegramConfirmation";
import { newIdempotencyKey } from "../lib/idempotency";
import type { SyncSnapshot } from "../hooks/useSnapshot";
import { LayoutContext } from "../components/Layout";
import { useT } from "../hooks/useT";
import { hapticError, hapticSuccess } from "../lib/telegram";
import { cmp8, format8 } from "../lib/format";
import { readExchangeD8 } from "../lib/exchangeAmounts";
import { normalizeExchangePreview } from "../services/exchange.service";
import { Card } from "../components/ui/Card";
import { ExchangePanel } from "../components/ExchangePanel";
import {
  useExchangeConvert,
  useExchangePreview,
} from "../queries/useExchange";
import { useInterfaceCustomization } from
  "../hooks/useInterfaceCustomization";
import { useInterfaceVariantSurface } from
  "../hooks/useInterfaceVariantSurface";

type ExchangePageProps = { tg_id: number | null; snap: SyncSnapshot | null };

class ExchangeRenderBoundary extends React.Component<
  React.PropsWithChildren<{ fallback: (retry: () => void) => React.ReactNode }>,
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? this.props.fallback(() => this.setState({ failed: false }))
      : this.props.children;
  }
}

function ExchangeRecovery(props: { retry: () => void }) {
  const t = useT();
  return (
    <Card title={t("exchange.title")} className="efhc-exchange-card-variant">
      <div role="status" data-notification className="text-sm efhc-text-muted">
        {t("exchange.preview_unavailable_detail")}
      </div>
      <Button type="button" variant="secondary" onClick={props.retry}>
        {t("common.refresh")}
      </Button>
    </Card>
  );
}

export default function ExchangePage(props: ExchangePageProps) {
  const t = useT();
  const router = useRouter();
  const owner = useAuthOwnerGlobalId();
  return (
    <ExchangeRenderBoundary key={owner ?? "guest"} fallback={(retry) => (
      <GamePageShell className="efhc-exchange-shell">
        <GameHero title={t("exchange.title")} detail={t("exchange.one_way_energy_detail")} />
        <ExchangeRecovery retry={retry} />
        <Button type="button" variant="secondary" onClick={() => void router.push("/withdraw")}>
          {t("exchange.withdraw_title")} EFHCm
        </Button>
      </GamePageShell>
    )}>
      <ExchangePageContent {...props} />
    </ExchangeRenderBoundary>
  );
}

function ExchangePageContent(props: ExchangePageProps) {
  const { confirm, toast, settings } = useContext(LayoutContext);
  const router = useRouter();
  const customization = useInterfaceCustomization();
  const heroSurface = useInterfaceVariantSurface<HTMLElement>("XH");
  const statsSurface = useInterfaceVariantSurface<HTMLDivElement>("XS", { registerDots: false, interactive: false });
  const t = useT();
  const globalId = useAuthOwnerGlobalId();
  const tg_id = props.tg_id;
  const previewQuery = useExchangePreview();
  const exchangeMutation = useExchangeConvert();

  // Share the same backend-confirmed source used by Energy's available chip.
  // Never replace a missing preview with an unrelated sync snapshot.
  const preview = previewQuery.data ? normalizeExchangePreview(previewQuery.data) : null;
  const availableKwh = preview?.available_kwh ?? null;
  const maxExchangeableKwh = preview?.max_exchangeable_kwh ?? null;
  const mainBalance = readExchangeD8(props.snap?.profile?.main_balance);
  const unavailable = previewQuery.isError || preview === null;
  const canExchange = useMemo(
    () => !unavailable && maxExchangeableKwh !== null && cmp8(maxExchangeableKwh, "0.00000000") > 0,
    [unavailable, maxExchangeableKwh],
  );
  const previewError = !preview && (previewQuery.error || previewQuery.data)
    ? publicApiErrorMessage(previewQuery.error, t, "exchange.preview_unavailable_detail")
    : "";

  const withConfirmation = useTestTelegramConfirmation(globalId, {
    blocked: customization.mutationBlocked || unavailable,
    max: maxExchangeableKwh,
  }, true);

  const doPartialExchange = async (amountKwh: string, amountStillSelected: () => boolean) => {
    if (customization.mutationBlocked) return;
    if (!globalId) {
      toast(t("browser.auth_needed"), "info");
      return;
    }
    if (!canExchange || maxExchangeableKwh === null) return;
    const amount = format8(amountKwh);
    if (cmp8(amount, "0.00000000") <= 0) return;
    if (cmp8(amount, maxExchangeableKwh) > 0) return;
    await withConfirmation(
      () => confirm("convert", t("exchange.confirm_exchange_title"), t("exchange.confirm_exchange_detail"), t("exchange.interactive_confirm")),
      (latest) => !latest.blocked && latest.max !== null && amountStillSelected() && cmp8(amount, latest.max) <= 0,
      async (beforeSend, sameActor) => {
        try {
          await exchangeMutation.mutateAsync({
            amountKwh: amount,
            beforeSend,
            idempotencyKey: newIdempotencyKey(),
          });
          if (sameActor && !sameActor()) return;
          hapticSuccess(settings.haptics_enabled);
          toast(t("exchange.exchange_success"), "success");
        } catch (error: unknown) {
          if (sameActor && !sameActor()) return;
          const message = publicApiErrorMessage(error, t, "exchange.exchange_failed");
          if (!message) return;
          hapticError(settings.haptics_enabled);
          toast(message, "error");
        }
      },
    );
  };

  return (
    <GamePageShell
      className="efhc-exchange-shell"
      data-exchange-route-contract="current-user-no-tg-path"
      data-exchange-contract-proof="current-user"
      data-exchange-runtime-proof="react-query-transaction"
    >
      <GameHero
        ref={heroSurface.ref}
        {...heroSurface.handlers}
        className="efhc-exchange-hero"
        data-xh={heroSurface.variant}
        kicker={t("exchange.energy_exchange_kicker")}
        title={t("exchange.title")}
        detail={t("exchange.one_way_energy_detail")}
      >
        <div
          ref={statsSurface.ref}
          {...statsSurface.handlers}
          className="efhc-exchange-stats-surface"
          data-xs={statsSurface.variant}
        >
          <GameStatsGrid>
            <GameStat
              label={t("exchange.dashboard_available")}
              value={availableKwh ?? "—"}
            />
            <GameStat label={t("exchange.rate")} value="1 kWh = 1 EFHC" />
            <GameStat
              label={t("history.balance_main_asset")}
              value={mainBalance ?? "—"}
            />
          </GameStatsGrid>
        </div>
      </GameHero>

      <div className="efhc-exchange-body-variant">
      <ExchangeRenderBoundary key={globalId ?? "guest"} fallback={(retry) => <ExchangeRecovery retry={retry} />}>
        <ExchangePanel
          maxKwh={maxExchangeableKwh}
          unavailable={unavailable}
          previewError={previewError}
          onExchange={doPartialExchange}
          pending={exchangeMutation.isPending}
        />
      </ExchangeRenderBoundary>

      <div className="efhc-exchange-history-boundary">
        <span className="efhc-exchange-history-hint">
          {t("history.page_all_hint")}
        </span>
        <Button
          type="button"
          variant="secondary"
          className="efhc-exchange-history-link"
          data-open-profile="history"
          onClick={() => void router.push({ pathname: "/web-profile", query: { section: "history" } })}
        >
          {t("history.title")}
        </Button>
      </div>

      <Button
        type="button"
        className="w-full efhc-exchange-withdraw-button efhc-theme03-cta"
        variant="secondary"
        data-exchange-withdraw-entrypoint="restored-canonical"
        data-exchange-withdraw-width="exchange-action"
        onClick={() => void router.push("/withdraw")}
      >
        {t("exchange.withdraw_title")} EFHCm
      </Button>
      </div>
    </GamePageShell>
  );
}
