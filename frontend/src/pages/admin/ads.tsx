import React, { useEffect, useMemo, useRef, useState } from "react";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";
import { useRouter } from "next/router";

import { AdminPage } from "../../components/admin/AdminPage";
import { AdminDateField } from "../../components/admin/AdminDateField";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { Button } from "../../components/ui/Button";
import { AdminConfirmDialog } from "../../components/admin/AdminConfirmDialog";
import { TelegramStatusBadge } from "../../components/ui/telegram/TelegramStatusBadge";
import { adsCount, adsMoney, adsRate } from "../../lib/adminAdsMetrics";
import styles from "../../styles/admin-ads-analytics.module.css";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import { TelegramInfoBlock } from "../../components/ui/telegram/TelegramInfoBlock";
import { TelegramSectionRow } from "../../components/ui/telegram/TelegramSectionRow";
import { useT } from "../../hooks/useT";
import {
  ADMIN_ADS_DASHBOARD_PATH,
  ADMIN_ADS_PROVIDER_PATH,
  ADMIN_ADS_PROVIDER_SECRET_DELETE_PATH,
  ADMIN_ADS_PROVIDER_SECRET_REPLACE_PATH,
  ADMIN_ADS_PROVIDERS_PATH,
  ADMIN_ADS_REVENUE_OPTIMIZER_APPLY_PATH,
  ADMIN_ADS_REVENUE_OPTIMIZER_PATH,
  adminPath,
} from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { newIdempotencyKey } from "../../lib/idempotency";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";

type ConfigField = { name: string; secret: boolean; required: boolean };

type ProviderRow = {
  code: string;
  title: string;
  enabled: boolean;
  is_active: boolean;
  priority: number;
  miniapp_enabled: boolean;
  bot_enabled: boolean;
  rewarded_enabled: boolean;
  is_configured: boolean;
  configuration_status: string;
  verification_level: string;
  verification_mode: string;
  health: string;
  public_config: Record<string, unknown>;
  secret_masks: Record<string, string>;
  countries_allow: string[];
  countries_block: string[];
  languages_allow: string[];
  languages_block: string[];
  capabilities: string[];
  config_schema: ConfigField[];
  contract_status: string;
  source: string;
  note?: string;
  moderation_status?: string | null;
  last_success_at?: string | null;
  last_error_at?: string | null;
  last_error_code?: string | null;
};

type ProviderIncome = {
  days: number;
  impressions: number | null;
  revenue_usd: string | null;
  revenue_per_impression_usd: string | null;
};

type ProviderReports = {
  from_date: string;
  to_date: string;
  contributing_providers: number;
  overall: ProviderIncome;
  providers: Array<{
    provider: string;
    period: ProviderIncome;
    lifetime: ProviderIncome;
    supported: boolean;
    updated_at: string | null;
  }>;
};

type Dashboard = {
  provider_reports?: ProviderReports;
  period: string;
  overall: {
    ad_requests: number;
    impressions: number;
    completed_rewarded_views: number;
    rewarded_users: number;
    provider_no_fill: number;
    errors: number;
    fallback: number;
    efhcb_distributed: string;
    estimated_revenue_usd: string;
    confirmed_revenue_usd: string;
    revenue_per_1000_requests_usd: string;
    revenue_per_completed_ad_usd: string;
  };
  providers: Array<Record<string, unknown>>;
  geo: Array<Record<string, unknown>>;
  languages: Array<Record<string, unknown>>;
  tasks: Array<Record<string, unknown>>;
  timeline: Array<Record<string, unknown>>;
};

type Optimizer = {
  metric: string;
  min_requests: number;
  recommended_order: string[];
  ranked: Array<Record<string, unknown>>;
  insufficient_data: Array<Record<string, unknown>>;
  auto_apply_enabled: boolean;
};

type ProviderEdit = {
  providerCode: string;
  enabled: boolean;
  publicConfig: Record<string, string>;
};

const FIELD_LABELS: Record<string, string> = {
  reward_block_id: "Идентификатор блока награды",
  bot_block_id: "Идентификатор блока бота",
  bot_token: "Токен бота",
  rewarded_zone_id: "Идентификатор зоны с наградой",
  sdk_src: "Адрес SDK",
  ssp_id: "Идентификатор SSP",
  publisher_id: "Идентификатор издателя",
  widget_id: "Идентификатор виджета",
  bid_floor: "Минимальная ставка",
  script_src: "Адрес рекламного скрипта",
  api_key: "Ключ API статистики",
  report_tag_ids: "ID рекламных тегов проекта",
  report_widget_id: "Числовой ID площадки для статистики",
  postback_secret: "Секрет обратного уведомления",
  project_id: "Идентификатор проекта",
  partner_id: "Идентификатор партнёра для статистики",
  placement_id: "Идентификатор размещения",
  ad_unit_id: "Идентификатор рекламного блока",
  callback_secret: "Секрет обратного уведомления",
  min_view_sec: "Минимальное время просмотра",
  secret: "Технический секрет",
};

function neededConnectionField(provider: ProviderRow, field: ConfigField): boolean {
  return field.required || (provider.code === "adsgram" && provider.bot_enabled &&
    (field.name === "bot_block_id" || field.name === "bot_token")) ||
    (provider.code === "admaven" && ["api_key", "report_tag_ids"].includes(field.name)) ||
    (provider.code === "adexium" && ["api_key", "report_widget_id"].includes(field.name)) ||
    (provider.code === "richads" && field.name === "api_key") ||
    (provider.code === "gigapub" && ["partner_id", "api_key"].includes(field.name));
}

function editFromProvider(provider: ProviderRow): ProviderEdit {
  const publicConfig: Record<string, string> = {};
  for (const field of provider.config_schema || []) {
    if (!field.secret && neededConnectionField(provider, field)) {
      publicConfig[field.name] = String(provider.public_config?.[field.name] ?? "");
    }
  }
  return { providerCode: provider.code, enabled: provider.enabled, publicConfig };
}

/* PUT replaces the public-config map. Preserve hidden existing values and
   do not send hidden settings on ordinary updates. An env-only provider
   retains its current effective routing defaults when first materialized. */
function connectionSaveBody(provider: ProviderRow, edit: ProviderEdit) {
  const changed = Object.entries(edit.publicConfig).some(([name, value]) =>
    value !== String(provider.public_config?.[name] ?? ""));
  const preservedPublic = Object.fromEntries(provider.config_schema.filter((field) =>
    !field.secret && Object.prototype.hasOwnProperty.call(provider.public_config, field.name)
  ).map((field) => [field.name, provider.public_config[field.name]]));
  return {
    enabled: edit.enabled,
    ...(provider.source === "env" ? {
      priority: provider.priority,
      miniapp_enabled: provider.miniapp_enabled,
      bot_enabled: provider.bot_enabled,
      rewarded_enabled: provider.rewarded_enabled,
    } : {}),
    ...(changed ? { public_config: { ...preservedPublic, ...edit.publicConfig } } : {}),
  };
}

function fieldClass(): string {
  return "w-full rounded-xl border border-[color:var(--tg-section-separator-color)] bg-[color:var(--tg-secondary-bg-color)] px-3 py-2 text-sm text-[color:var(--tg-text-color)]";
}

function healthLabel(value: string): string {
  const map: Record<string, string> = {
    healthy: "Работает",
    degraded: "Есть ошибки",
    circuit_open: "Временно пропускается",
    probe: "Проверяется после паузы",
    unknown: "Ещё не проверен",
    not_integrated: "Не подключён",
  };
  return map[String(value || "").toLowerCase()] || "Статус не определён";
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className={styles.metric}>
    <dt>{label}</dt>
    <dd><AdminDecimalText value={value} /></dd>
  </div>;
}

function Metrics({ rows }: { rows: Array<[string, string]> }) {
  return <dl className={styles.metrics}>{rows.map(([label, value]) => <Metric key={label} label={label} value={value} />)}</dl>;
}

const PERIOD_OPTIONS = [
  ["24h", "24 ч"], ["7d", "7 дней"], ["30d", "30 дней"],
] as const;

export default function AdminAdsPage() {
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const router = useRouter();
  const selectedCode = typeof router.query.provider === "string" ? router.query.provider : null;
  const [edit, setEdit] = useState<ProviderEdit | null>(null);
  const [secretValues, setSecretValues] = useState<Record<string, string>>({});
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const analytics = useRef<HTMLDetailsElement>(null);
  const [optimizer, setOptimizer] = useState<Optimizer | null>(null);
  const [period, setPeriod] = useState("7d");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [customOpen, setCustomOpen] = useState(false);
  const [periodBusy, setPeriodBusy] = useState(false);
  const [optimizerBusy, setOptimizerBusy] = useState(false);
  const appliedRange = useRef({ customFrom: "", customTo: "" });
  const optimizerRequest = useRef<Promise<void> | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [secretDeletePending, setSecretDeletePending] = useState<{ code: string; field: string; title: string } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const selected = useMemo(
    () => providers.find((provider) => provider.code === selectedCode) || null,
    [providers, selectedCode],
  );

  async function loadProviders() {
    const rows = await adminApiRequest<ProviderRow[]>(ADMIN_ADS_PROVIDERS_PATH, "GET");
    const sorted = [...(Array.isArray(rows) ? rows : [])].sort((a, b) => a.priority - b.priority);
    setProviders(sorted);

  }

  const dashboardRequest = useRef(0);
  async function loadDashboard(nextPeriod = period, mode: "page" | "display-refresh" = "display-refresh",
    range = appliedRange.current) {
    const request = ++dashboardRequest.current;
    const query = new URLSearchParams({ period: nextPeriod });
    const { customFrom, customTo } = range;
    if (nextPeriod === "custom") {
      if (!customFrom || !customTo || customFrom > customTo) throw new Error("Укажите корректный период.");
      query.set("date_from", `${customFrom}T00:00:00Z`);
      query.set("date_to", `${customTo}T23:59:59Z`);
    }
    const data = await adminApiRequest<Dashboard>(`${ADMIN_ADS_DASHBOARD_PATH}?${query.toString()}`, "GET", {}, mode);
    if (request === dashboardRequest.current) {
      setDashboard(data);
      setPeriod(nextPeriod);
      if (nextPeriod === "custom") appliedRange.current = range;
    }
  }

  async function selectPeriod(value: string) {
    if (periodBusy || busyAction !== null) return;
    setErrorMessage(null);
    if (value === period && value !== "custom") { setCustomOpen(false); return; }
    if (value === "custom" && period === "custom" && customFrom === appliedRange.current.customFrom &&
        customTo === appliedRange.current.customTo) return;
    if (value === "custom" && (!customFrom || !customTo || customFrom > customTo)) {
      setErrorMessage("Укажите корректный период.");
      return;
    }
    setPeriodBusy(true);
    try {
      await loadDashboard(value, "page", { customFrom, customTo });
      if (value !== "custom") setCustomOpen(false);
    } catch (error: unknown) {
      setErrorMessage(adminSafeLoadError(error, t));
    } finally {
      setPeriodBusy(false);
    }
  }

  async function loadOptimizer(mode: "page" | "display-refresh" = "display-refresh") {
    if (!analytics.current?.open) return;
    if (optimizerRequest.current) return optimizerRequest.current;
    setOptimizerBusy(true);
    const pending = adminApiRequest<Optimizer>(`${ADMIN_ADS_REVENUE_OPTIMIZER_PATH}?period=30d&min_requests=20`, "GET", {}, mode)
      .then(data => { setOptimizer(data); })
      .finally(() => { optimizerRequest.current = null; setOptimizerBusy(false); });
    optimizerRequest.current = pending;
    return pending;
  }

  function recalculateOptimizer() {
    setErrorMessage(null);
    void loadOptimizer().catch(error => setErrorMessage(adminSafeLoadError(error, t)));
  }

  async function load(mode: "page" | "display-refresh" = "display-refresh") {
    setLoading(true);
    setErrorMessage(null);
    try {
      await Promise.all([loadProviders(), loadDashboard(period, mode), loadOptimizer(mode)]);
    } catch (e: unknown) {
      setErrorMessage(adminSafeLoadError(e, t));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load("page"); }, []);

  useEffect(() => { setEdit(selected ? editFromProvider(selected) : null); }, [selected]);
  useEffect(() => {
    setSecretValues({});
    setMessage(null);
    setErrorMessage(null);
  }, [selectedCode]);

  async function action(name: string, fn: () => Promise<void>): Promise<void> {
    setBusyAction(name);
    setErrorMessage(null);
    setMessage(null);
    try {
      await fn();
      await Promise.all([loadProviders(), loadDashboard(), loadOptimizer()]);
    } catch (e: unknown) {
      setErrorMessage(adminUiErrorMessage(e, t));
    } finally {
      setBusyAction(null);
    }
  }

  async function saveProvider(): Promise<void> {
    if (!selected || !edit || edit.providerCode !== selected.code) return;
    await action(`save:${selected.code}`, async () => {
      await adminApiRequest(
        adminPath(ADMIN_ADS_PROVIDER_PATH, { code: selected.code }),
        "PUT",
        { idempotencyKey: newIdempotencyKey(), body: connectionSaveBody(selected, edit) },
      );
      setMessage("Настройки рекламного сервиса сохранены.");
    });
  }

  async function replaceSecret(field: string): Promise<void> {
    if (!selected) return;
    const value = String(secretValues[field] || "").trim();
    if (!value) {
      setErrorMessage("Введите новое значение секрета.");
      return;
    }
    await action(`secret:${selected.code}:${field}`, async () => {
      await adminApiRequest(
        adminPath(ADMIN_ADS_PROVIDER_SECRET_REPLACE_PATH, { code: selected.code }),
        "POST",
        { body: { field, value }, idempotencyKey: newIdempotencyKey() },
      );
      setSecretValues((current) => ({ ...current, [field]: "" }));
      setMessage("Секрет заменён. Сохранённое значение повторно не показывается.");
    });
  }

  async function deleteSecret(field: string): Promise<void> {
    if (!selected || !secretDeletePending || selected.code !== secretDeletePending.code || field !== secretDeletePending.field || busyAction !== null) return;
    await action(`delete-secret:${selected.code}:${field}`, async () => {
      await adminApiRequest(
        adminPath(ADMIN_ADS_PROVIDER_SECRET_DELETE_PATH, { code: selected.code }),
        "POST",
        { body: { field }, idempotencyKey: newIdempotencyKey() },
      );
      setMessage("Секрет удалён.");
    });
    setSecretDeletePending(null);
  }

  async function applyOptimizer(): Promise<void> {
    await action("optimizer", async () => {
      const result = await adminApiRequest<Optimizer>(ADMIN_ADS_REVENUE_OPTIMIZER_APPLY_PATH, "POST", {
        body: { period: "30d", min_requests: 20 },
        idempotencyKey: newIdempotencyKey(),
      });
      setOptimizer(result);
      setMessage("Глобальный порядок обновлён по внутренней телеметрии.");
    });
  }

  const connectionFields = selected ? selected.config_schema.filter((field) => neededConnectionField(selected, field)) : [];
  const publicFields = connectionFields.filter((field) => !field.secret);
  const secretFields = connectionFields.filter((field) => field.secret);
  const report = dashboard?.provider_reports;
  const periodViews = dashboard?.overall.completed_rewarded_views || 0;
  const periodRevenue = report?.overall.revenue_usd;
  const revenueLabel = periodRevenue == null ? "Нет данных" : /^[+-]?0+(?:\.0*)?(?:e[+-]?\d+)?$/i.test(String(periodRevenue)) ? "$0.00" : "$" + periodRevenue;
  const periodLabel = period === "24h" ? "24 часа" : period === "7d" ? "7 дней" : period === "30d" ? "30 дней" : "выбранный период";
  function providerTitle(code: unknown): string {
    if (typeof code !== "string" || !code) return "—";
    return providers.find(provider => provider.code === code)?.title || code;
  }
  const reportRows = providers.filter(provider => provider.code !== "builtin_timer").map(provider => ({
    provider,
    reported: report?.providers.find(row => row.provider === provider.code),
    telemetry: dashboard?.providers.find(row => row.provider === provider.code),
  }));
  const periodBusyOrAction = periodBusy || loading || busyAction !== null;
  function openProvider(provider: ProviderRow) {
    if (busyAction !== null) return;
    void router.push({ pathname: "/admin/ads", query: { provider: provider.code } }, undefined, { shallow: true });
  }

  return (
    <AdminPage title={selected?.title || t("admin.ads")} compactNavigation backHref={selectedCode ? "/admin/ads" : "/admin"} onRefresh={() => load()} refreshBusy={loading || periodBusy || Boolean(busyAction)}>
      <div className="space-y-4" data-eam-family="EAM-ADMIN-023" data-admin-ads-surface="tasks-simple" data-admin-ads-owner-correction="owner-layout">
        {errorMessage ? <TelegramEmptyState notification title="Не удалось обновить данные рекламных сервисов." detail={errorMessage} /> : null}
        {message ? <TelegramInfoBlock title="Результат">{message}</TelegramInfoBlock> : null}

        {!selectedCode ? <AdminSectionCard
          title="Карта рекламы"
        >
          <div className="grid grid-cols-2 gap-2" data-admin-ads-map="provider-metrics" data-admin-ads-period-metrics="selected-period">
            {[
              ["Успешных просмотров", String(periodViews), periodLabel],
              ["Доход", revenueLabel, periodLabel],
            ].map(([label, value, note]) => (
              <div
                key={String(label)}
                data-admin-ads-metric="true"
                className="efhc-admin-ads-summary-secondary efhc-admin-ads-summary-secondary-v354 grid gap-1 rounded-xl border border-[color:var(--efhc-admin-canon-border)] px-3 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center"
              >
                <div><strong className="text-sm">{label}</strong><div className="text-xs efhc-text-muted">{note}</div></div>
                <strong className="efhc-admin-ads-summary-value text-sm tabular-nums sm:text-right"><AdminDecimalText value={value} /></strong>
              </div>
            ))}
          </div>
        </AdminSectionCard> : null}

        <AdminSectionCard title={selectedCode ? "Подключение сервиса" : "Рекламные сервисы"}>
          <div className="grid gap-4">
            {!selectedCode ? <div className="efhc-admin-ads-provider-cards space-y-2" data-admin-ads-position-layout="withdrawal-cards">
              {providers.filter(provider => provider.code !== "builtin_timer").map((provider) => (
                <TelegramSectionRow
                  key={provider.code}
                  compact
                  title={provider.title}
                  subtitle={`${provider.enabled ? "Включён" : "Выключен"} · ${provider.is_configured ? "настроен" : "нужна настройка"}`}
                  onClick={() => openProvider(provider)}
                  className={`efhc-admin-ads-provider-row ${selected?.code === provider.code ? "efhc-admin-ads-provider-row-active efhc-admin-ads-provider-row-active-v354" : ""}`}
                  rightSlot={<span className="text-xs efhc-text-muted">{healthLabel(provider.health)}</span>}
                />
              ))}
              {!providers.length && !loading ? <TelegramEmptyState title="Рекламные сервисы не найдены" /> : null}
              {providers.filter(provider => provider.code === "builtin_timer").map(provider => <div key={provider.code} className="pt-3" data-admin-ads-diagnostics="true"><span className="text-xs efhc-text-muted">Диагностика</span><TelegramSectionRow compact title={provider.title} subtitle={provider.enabled ? "Включён" : "Выключен"} onClick={() => openProvider(provider)} /></div>)}
            </div> : null}

            {selectedCode ? <div className="efhc-admin-ads-editor-card rounded-2xl border border-[color:var(--efhc-admin-canon-border)] p-3">
              {selected && edit && edit.providerCode === selected.code ? (
                <div className="space-y-4" data-admin-ads-provider-editor={selected.code}>
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <strong className="block">{selected.title}</strong>
                    <span className="text-xs efhc-text-muted">
                      {["CABINET_CONTRACT_REQUIRED", "PENDING_RUNTIME_INTEGRATION"].includes(selected.contract_status) ? "Требуется подтверждённая интеграция" : !selected.is_configured ? "Требуется настройка" : healthLabel(selected.health)}
                    </span>
                  </div>

                  <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={edit.enabled} disabled={["PENDING_RUNTIME_INTEGRATION", "CABINET_CONTRACT_REQUIRED"].includes(selected.contract_status)} onChange={(e) => setEdit({ ...edit, enabled: e.target.checked })} />Включить сервис</label>

                  <div className="grid gap-3" data-admin-ads-api-connection-panel={selected.code} data-admin-flat-group="true">
                    {publicFields.map((field) => (
                      <label key={field.name} className="space-y-1 text-sm"><span>{FIELD_LABELS[field.name] || field.name}</span><input className={fieldClass()} value={edit.publicConfig[field.name] || ""} onChange={(e) => setEdit({ ...edit, publicConfig: { ...edit.publicConfig, [field.name]: e.target.value } })} /></label>
                    ))}
                    {secretFields.map((field) => (
                      <div key={field.name} className="space-y-1">
                        <label className="text-sm" htmlFor={`ads-secret-${selected.code}-${field.name}`}>
                          {FIELD_LABELS[field.name] || field.name} · {selected.secret_masks[field.name] || "не сохранено"}
                        </label>
                        <div className="grid gap-2">
                          <input id={`ads-secret-${selected.code}-${field.name}`} className={fieldClass()} type="password" autoComplete="new-password" value={secretValues[field.name] || ""} onChange={(e) => setSecretValues((current) => ({ ...current, [field.name]: e.target.value }))} placeholder="Новое значение" />
                          <div className="grid grid-cols-2 gap-2">
                            <Button onClick={() => void replaceSecret(field.name)} disabled={busyAction !== null}>Заменить</Button>
                            <Button variant="secondary" onClick={() => setSecretDeletePending({ code: selected.code, field: field.name, title: selected.title })} disabled={!selected.secret_masks[field.name] || busyAction !== null}>Удалить</Button>
                          </div>
                        </div>
                      </div>
                    ))}
                    <Button onClick={() => void saveProvider()} disabled={busyAction !== null}>Сохранить</Button>
                  </div>
                </div>
               ) : <TelegramEmptyState title={loading ? "Загрузка…" : "Рекламный сервис не найден"} />}
            </div> : null}
          </div>
        </AdminSectionCard>

        {!selectedCode ? <details
          ref={analytics}
          onToggle={event => {
            if (event.currentTarget.open && optimizer === null) void loadOptimizer("page").catch(error => setErrorMessage(adminSafeLoadError(error, t)));
          }}
          className="efhc-admin-ads-analytics-card rounded-3xl border border-[color:var(--tg-hint)]/20 p-4" data-admin-ads-analytics="collapsed">
          <summary className="cursor-pointer text-sm font-semibold">Статистика и оптимизация рекламы</summary>
          <div className={styles.analytics} data-admin-ads-compact-analytics="true">
            <section className={styles.block} aria-label="Период статистики">
              <h3>Период статистики</h3>
              <div className={styles.periodButtons}>
                {PERIOD_OPTIONS.map(([value,label]) => <Button key={value} variant="secondary"
                  aria-pressed={!customOpen && period === value} disabled={periodBusyOrAction}
                  onClick={() => void selectPeriod(value)}>{label}</Button>)}
                <Button variant="secondary" aria-pressed={customOpen || period === "custom"}
                  disabled={periodBusyOrAction} onClick={() => setCustomOpen(true)}>Свой период</Button>
              </div>
              {customOpen || period === "custom" ? <div className={styles.customPeriod}>
                <AdminDateField className={fieldClass()} value={customFrom} onChange={setCustomFrom} label="Начало периода" />
                <AdminDateField className={fieldClass()} value={customTo} onChange={setCustomTo} label="Окончание периода" />
                <Button disabled={periodBusyOrAction || !customFrom || !customTo || customFrom > customTo}
                  onClick={() => void selectPeriod("custom")}>Применить период</Button>
              </div> : null}
            </section>

            <section className={styles.block} data-admin-ads-provider-performance="true">
              <h3>Результаты сервисов</h3>
              <p className={styles.hint}>Отчёты сетей · {report ? `${report.from_date} — ${report.to_date} UTC` : "нет данных"}
                {report && <> · {report.contributing_providers} из 7 сетей</>}</p>
              {reportRows.length === 0 && <p className={styles.hint}>Нет данных о сервисах.</p>}
              <div className={styles.rows}>
                {reportRows.map(({ provider, reported, telemetry }) => {
                  const selectedReport = reported?.period;
                  const hasReport = Boolean(selectedReport && selectedReport.days > 0 &&
                    selectedReport.impressions != null && selectedReport.revenue_usd != null);
                  const status = hasReport ? `${selectedReport?.days} дн.` : reported?.supported ? "Нет отчёта" : "Отчёт недоступен";
                  return <div className={styles.row} key={provider.code} data-admin-ads-performance-provider={provider.code}>
                    <div className={styles.rowHeader}>
                      <strong>{provider.title}</strong>
                      <TelegramStatusBadge label={status} tone={hasReport ? "connected" : "neutral"} />
                    </div>
                    {hasReport ? <Metrics rows={[
                      ["Показы · сеть", adsCount(selectedReport?.impressions)],
                      ["Доход · сеть", adsMoney(selectedReport?.revenue_usd)],
                      ...(selectedReport?.revenue_per_impression_usd != null ? [["Доход за показ", adsMoney(selectedReport.revenue_per_impression_usd)] as [string,string]] : []),
                      ...(telemetry?.completions != null ? [["Завершено · EFHC", adsCount(telemetry.completions)] as [string,string]] : []),
                    ]} /> : telemetry?.completions != null ? <Metrics rows={[
                      ["Завершено · EFHC", adsCount(telemetry.completions)],
                    ]} /> : null}
                  </div>;
                })}
              </div>
            </section>

            <section className={styles.block} data-admin-ads-optimizer="manual">
              <div className={styles.rowHeader}>
                <h3>Оптимизация</h3>
                <TelegramStatusBadge label={optimizerBusy ? "Расчёт…" : optimizer?.recommended_order?.length ? "Есть рекомендация" : optimizer ? "Мало данных" : "Нет данных"} tone={optimizer?.recommended_order?.length ? "connected" : "neutral"} />
              </div>
              <p className={styles.hint}>Внутренняя статистика · 30 дней</p>
              {optimizer?.recommended_order?.length ? <ol className={styles.order}>
                {optimizer.recommended_order.map(code => <li key={code}>{providerTitle(code)}</li>)}
              </ol> : null}
              <div className={styles.optimizerActions}>
                <Button variant="secondary" onClick={recalculateOptimizer} disabled={optimizerBusy || busyAction !== null}>Пересчитать</Button>
                <Button onClick={() => void applyOptimizer()} disabled={optimizerBusy || !optimizer?.recommended_order?.length || busyAction !== null}>Применить порядок</Button>
              </div>
            </section>

            <details className={styles.detail} data-admin-ads-detail="telemetry">
              <summary>Внутренние показатели</summary>
              <div className={styles.rows}>
                {(dashboard?.providers || []).length === 0 && <p className={styles.hint}>Нет данных за период.</p>}
                {(dashboard?.providers || []).map(row => <div key={String(row.provider)} className={styles.row} data-admin-ads-telemetry-provider={String(row.provider)}>
                  <strong>{providerTitle(row.provider)}</strong>
                  <Metrics rows={[
                    ["Запросы", adsCount(row.requests)],
                    ["Заполнение", adsRate(row.fill_rate, row.requests)],
                    ["Показы · EFHC", adsCount(row.shows)],
                    ["Завершение", adsRate(row.completion_rate, row.shows)],
                    ["Учтено", adsRate(row.valued_rate, row.completions)],
                    ["Клики", adsCount(row.clicks)],
                    ["Нет рекламы", adsCount(row.no_fill)],
                    ["Ошибки", adsCount(row.errors)],
                    ["Резервные переходы", adsCount(row.fallback_out)],
                  ]} />
                </div>)}
                {(report?.providers || []).some(row => row.lifetime.revenue_usd != null) ? <div className={styles.row}>
                  <strong>Доход сетей за всё время</strong>
                  <Metrics rows={(report?.providers || []).filter(row => row.lifetime.revenue_usd != null)
                    .map(row => [providerTitle(row.provider), adsMoney(row.lifetime.revenue_usd)] as [string,string])} />
                </div> : null}
              </div>
            </details>

            <details className={styles.detail} data-admin-ads-detail="audience">
              <summary>Страны, языки и задания</summary>
              <div className={styles.rows}>
                <div className={styles.row}>
                  <div className={styles.rowHeader}><strong>Страны</strong><span className={styles.hint}>Просмотры</span></div>
                  {(dashboard?.geo || []).length === 0 ? <p className={styles.hint}>Нет данных.</p> : null}
                  {(dashboard?.geo || []).slice(0,20).map(row => <div key={String(row.country)} className={styles.dimensionRow}>
                    <span>{String(row.country)}{row.best_provider ? <small>По статистике: {providerTitle(row.best_provider)}</small> : null}</span>
                    <strong>{adsCount(row.successful_views)}</strong>
                  </div>)}
                </div>
                <div className={styles.row}>
                  <div className={styles.rowHeader}><strong>Языки</strong><span className={styles.hint}>Просмотры</span></div>
                  {(dashboard?.languages || []).length === 0 ? <p className={styles.hint}>Нет данных.</p> : null}
                  {(dashboard?.languages || []).map(row => <div key={String(row.language)} className={styles.dimensionRow}>
                    <span>{String(row.language)}</span><strong>{adsCount(row.successful_views)}</strong>
                  </div>)}
                </div>
                <div className={styles.row}>
                  <div className={styles.rowHeader}><strong>Задания</strong><span className={styles.hint}>Выполнено</span></div>
                  {(dashboard?.tasks || []).length === 0 ? <p className={styles.hint}>Нет данных.</p> : null}
                  {(dashboard?.tasks || []).slice(0,20).map((row,index) => <div key={`${String(row.task)}:${index}`} className={styles.dimensionRow}>
                    <span>{String(row.task)}<small>Основной: {row.primary_provider ? providerTitle(row.primary_provider) : "авто"} · фактический: {providerTitle(row.actual_provider)}</small></span>
                    <strong>{adsCount(row.completions)}</strong>
                  </div>)}
                </div>
              </div>
            </details>
          </div>
        </details> : null}
      </div>
      <AdminConfirmDialog open={Boolean(secretDeletePending && selected?.code === secretDeletePending.code)}
        title="Удалить сохранённый секрет" busy={busyAction !== null}
        description={<><p>{secretDeletePending?.title}</p><p className="mt-2">Удалить сохранённые данные поля «{secretDeletePending ? (FIELD_LABELS[secretDeletePending.field] || secretDeletePending.field) : ""}»?</p></>}
        confirmLabel="Удалить" onCancel={() => { if (busyAction === null) setSecretDeletePending(null); }}
        onConfirm={async () => { if (secretDeletePending) await deleteSecret(secretDeletePending.field); }} />
    </AdminPage>
  );
}
