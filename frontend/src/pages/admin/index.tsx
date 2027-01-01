import React, { useCallback, useEffect, useState } from "react";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";

import {
  AdminAppButtonGrid,
  type AdminAppItem,
} from "../../components/admin/AdminAppButtonGrid";
import { AdminPage } from "../../components/admin/AdminPage";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { AdminStatCard } from "../../components/admin/AdminStatCard";
import { fitAdminLabel } from "../../components/admin/fitAdminLabel";
import { Button } from "../../components/ui/Button";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import { useT } from "../../hooks/useT";
import { adminUiErrorMessage } from "../../lib/adminError";
import {
  ADMIN_REPORTS_OVERVIEW_PATH,
} from "../../lib/api/generated/adminSeams";
import { formatFixedDown, fromScaledBigint, toScaledBigintDown } from "../../lib/format";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";

type Overview = {
  ok: boolean;
  ts: string;
  counters?: Record<string, number>;
  facts?: Record<string, string>;
  notes?: string | null;
};

const ADMIN_MODULES: AdminAppItem[] = [
  { href: "/admin/users", label: "Пользователи", category: "finance" },
  { href: "/admin/bank", label: "Банк EFHC", category: "finance" },
  { href: "/admin/withdrawals", label: "Выплаты", category: "finance" },
  { href: "/admin/vip-nft", label: "Выдача VIP NFT", category: "commerce" },
  { href: "/admin/shop", label: "Магазин", category: "commerce" },
  { href: "/admin/tasks", label: "Задания", category: "engagement" },
  { href: "/admin/ads", label: "Рекламные сервисы", category: "engagement" },
  { href: "/admin/hub", label: "Центр ссылок HUB", category: "engagement" },
  { href: "/admin/panels-referrals", label: "Панели и Рефералы", category: "engagement" },
  { href: "/admin/backup", label: "Бэкап", category: "system" },
  { href: "/admin/efhc-deposits", label: "Входящие платежи EFHC", category: "finance" },
  { href: "/admin/bonuses", label: "Аналитика бонусов", category: "analytics" },
  { href: "/admin/reports", label: "Отчёты и журналы", category: "analytics" },
  { href: "/admin/shop?module=orders", label: "Аналитика заказов", category: "commerce" },
  { href: "/admin/system", label: "Система и диагностика", category: "system" },
  { href: "/admin/economy", label: "Экономика проекта", category: "analytics" },
];

function bankPercentWidth(value: string | undefined): string {
  try {
    const scaled = toScaledBigintDown(value || "0.00000000", 8);
    const absolute = scaled < 0n ? -scaled : scaled;
    const clamped = absolute > 10_000_000_000n ? 10_000_000_000n : absolute;
    return `${fromScaledBigint(clamped, 8)}%`;
  } catch {
    return "0%";
  }
}

// ADM-00 presentation only. Exact source values and finance remain untouched.
function homeWholeLabel(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  try {
    return formatFixedDown(value, 0);
  } catch {
    return "—";
  }
}

function bankPercentLabel(value: string | undefined): string {
  try {
    return `${formatFixedDown(String(value || "0").replace(",", "."), 2)}%`;
  } catch {
    return "—";
  }
}

export default function AdminHome() {
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async (readMode: "page" | "fresh" = "fresh") => {
    setMessage(null);
    try {
      setOverview(await adminApiRequest<Overview>(ADMIN_REPORTS_OVERVIEW_PATH, "GET", {}, readMode));
    } catch (error: unknown) {
      setOverview(null);
      setMessage(adminUiErrorMessage(error, t));
    }
  }, [adminApiRequest, t]);

  useEffect(() => { void load("page"); }, [load]);

  const facts = overview?.facts || {};
  const urgentQueues = [
    { href: "/admin/withdrawals", label: "Выплатить", queue: "withdrawals", count: overview?.ok === true ? overview.counters?.withdrawals_waiting : undefined },
    { href: "/admin/vip-nft", label: "Выдать NFT", queue: "vip-nft", count: overview?.ok === true ? overview.counters?.vip_nft_waiting : undefined },
  ].map(({ count, ...queue }) => ({ ...queue, count: typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? String(count) : "—" }));

  return (
    <AdminPage
      refreshBankSnapshot={false}
      title="Админ режим"
      exitActions={urgentQueues.map(({ href, label, queue, count }) => (
        <Button key={href} href={href} variant="secondary"
          className="efhc-admin-home-urgent-button"
          data-app-navigation="admin-queue"
          data-admin-queue={queue}
          data-admin-queue-count={String(count)}
          aria-label={`${label}: ${count}`}>
          <span className="efhc-admin-control-label" ref={fitAdminLabel}>{label} <AdminDecimalText value={count} /></span>
        </Button>
      ))}
    >
      {message ? (
        <AdminSectionCard title="Результат операции" subtitle={message}>
          <div className="flex justify-end">
            <Button variant="secondary" onClick={() => void load()}>Обновить данные</Button>
          </div>
        </AdminSectionCard>
      ) : null}

      <div className="efhc-admin-home-metrics">
        <div className="admin-reference-stats grid gap-3 md:grid-cols-4" data-admin-business-summary="true" data-efhc-admin-canon-home-stats="v866">
          <AdminStatCard label="Пользователи" value={homeWholeLabel(overview?.counters?.users_total)} decimal tone="success" />
          <AdminStatCard label="Активные панели" value={homeWholeLabel(overview?.facts?.panels_total_active)} decimal tone="neutral" />
          <AdminStatCard label="Сгенерировано kWh" value={homeWholeLabel(overview?.facts?.users_total_generated_kwh)} decimal tone="neutral" />
          <AdminStatCard label="Основной баланс EFHCm" value={homeWholeLabel(overview?.facts?.users_total__main__efhc)} decimal tone="neutral" />
        </div>

        <div className="efhc-admin-home-bank-charts admin-home-bank-charts admin-home-bank-charts-v218" data-admin-home-bank-charts="reserve-left-circulation-right" data-efhc-admin-canon-bank="v866" data-eam-family="EAM-ADMIN-003">
          {[
            { key: "reserve", label: "Резерв Банка EFHC", amount: facts.bank_metrics_reserve_efhc, percent: facts.bank_metrics_reserve_pct },
            { key: "circulation", label: "В обороте EFHC", amount: facts.bank_metrics_circulation_efhc, percent: facts.bank_metrics_circulation_pct },
          ].map((chart) => (
            <article key={chart.key} data-bank-chart={chart.key}>
              <span>{chart.label}</span>
              <strong ref={fitAdminLabel}><AdminDecimalText value={facts.bank_metrics_ready === "1" ? homeWholeLabel(chart.amount || "0.00000000") : "—"} /></strong>
              <b>{facts.bank_metrics_ready === "1" ? bankPercentLabel(chart.percent) : "—"}</b>
              <div aria-label={`${chart.label}: ${bankPercentLabel(chart.percent)}`} role="img"><i style={{ width: bankPercentWidth(chart.percent) }} /></div>
            </article>
          ))}
        </div>
      </div>

      <AdminSectionCard title="Административные модули">
        <AdminAppButtonGrid items={ADMIN_MODULES} />
      </AdminSectionCard>

      {!overview && !message ? (
        <TelegramEmptyState
          title="Данные пока не загружены"
          detail="Нажмите обновить, чтобы запросить текущие показатели."
          actionLabel={t("common.refresh")}
          onAction={() => void load()}
        />
      ) : null}

    </AdminPage>
  );
}
