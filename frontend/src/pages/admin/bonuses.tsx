import React, { useMemo, useState } from "react";

import {
  AdminBonusesCompactOverview,
  type AdminBonusMapKey,
  type AdminBonusSummary,
} from "../../components/admin/AdminBonusesAnalytics";
import { AdminPage } from "../../components/admin/AdminPage";
import { useAdminDisplayCheckboxes } from "../../hooks/admin/useAdminDisplayCheckboxes";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { Button } from "../../components/ui/Button";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import { useT } from "../../hooks/useT";
import { adminUiErrorMessage } from "../../lib/adminError";
import { ADMIN_BONUSES_PATH } from "../../lib/api/generated/adminSeams";
import { useAdminFirstPage } from "../../queries/useAdminLinkedTransport";

type BonusActivity = {
  ok: boolean;
  summary: AdminBonusSummary;
  items: { global_id?: string | null }[];
};

type PeriodPreset = "all" | "24h" | "7d" | "30d" | "90d" | "custom";

const PERIOD_MS: Record<Exclude<PeriodPreset, "all" | "custom">, number> = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
  "30d": 30 * 24 * 60 * 60 * 1000,
  "90d": 90 * 24 * 60 * 60 * 1000,
};

function customDateIso(value: string, endOfDay: boolean): string | null {
  if (!value) return null;
  const parsed = new Date(`${value}${endOfDay ? "T23:59:59.999" : "T00:00:00.000"}`);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}

const BONUS_MAP_DEFAULTS: Record<AdminBonusMapKey, boolean> = {
  total: true,
  tasks: true,
  referrals: true,
  manual: true,
};

export default function AdminBonusesPage() {
  const t = useT();
  const [period, setPeriod] = useState<PeriodPreset>("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [visibleSources, setVisibleSources] = useAdminDisplayCheckboxes("bonuses", BONUS_MAP_DEFAULTS);

  const queryString = useMemo(() => {
    const q = new URLSearchParams({ summary_only: "true", limit: "1", offset: "0" });
    if (period === "custom") {
      const from = customDateIso(dateFrom, false);
      const to = customDateIso(dateTo, true);
      if (from) q.set("date_from", from);
      if (to) q.set("date_to", to);
    }
    return q.toString();
  }, [dateFrom, dateTo, period]);

  const periodMs = period === "all" || period === "custom" ? undefined : PERIOD_MS[period];
  const first = useAdminFirstPage<BonusActivity>(
    ADMIN_BONUSES_PATH, queryString, true, periodMs,
  );
  const summary = first.data?.result.summary;
  const readError = first.error
    ? adminUiErrorMessage(first.error, t, "admin.errors.load_failed")
    : "";

  function refresh() {
    void first.refetch({ cancelRefetch: false });
  }

  return (
    <AdminPage title="Аналитика бонусов" compactNavigation backHref="/admin" onRefresh={refresh} refreshBusy={first.isFetching}>
      <div
        className="efhc-bonuses-analytics"
        data-admin-bonuses-authority="FRONTEND_v187_COMPACT_BANK_DENSITY"
        data-eam-family="EAM-ADMIN-012"
      >
        <span className="text-xs efhc-text-muted">Только просмотр</span>
        {summary ? (
          <AdminBonusesCompactOverview
            summary={summary}
            visibleSources={visibleSources}
            onToggleSource={setVisibleSources}
          />
        ) : null}
        {readError ? (
          <TelegramEmptyState notification
            title="Не удалось загрузить начисления"
            detail={readError}
            actionLabel="Повторить"
            onAction={refresh}
          />
        ) : !summary && first.isLoading ? (
          <LoadingIndicator />
        ) : null}

        <AdminSectionCard
          title="Фильтры аналитики"
          actions={(
            <Button
              onClick={() => {
                setPeriod("all");
                setDateFrom("");
                setDateTo("");
              }}
              variant="ghost"
            >
              Сбросить
            </Button>
          )}
        >
          <div className="efhc-bonuses-periods" aria-label="Период аналитики">
            {([
              ["all", "Всё"],
              ["24h", "24 ч"],
              ["7d", "7 д"],
              ["30d", "30 д"],
              ["90d", "90 д"],
              ["custom", "Период"],
            ] as Array<[PeriodPreset, string]>).map(([value, label]) => (
              <Button
                key={value}
                onClick={() => setPeriod(value)}
                variant={period === value ? "primary" : "secondary"}
              >
                {label}
              </Button>
            ))}
          </div>

          {period === "custom" ? (
            <div className="efhc-bonuses-filter-grid">
                <label className="grid gap-1">
                  <span className="text-xs opacity-75">С даты</span>
                  <input
                    className="efhc-input"
                    type="date"
                    value={dateFrom}
                    onChange={(event) => setDateFrom(event.target.value)}
                  />
                </label>
                <label className="grid gap-1">
                  <span className="text-xs opacity-75">По дату</span>
                  <input
                    className="efhc-input"
                    type="date"
                    value={dateTo}
                    onChange={(event) => setDateTo(event.target.value)}
                  />
                </label>
            </div>
          ) : null}
        </AdminSectionCard>
      </div>
    </AdminPage>
  );
}
