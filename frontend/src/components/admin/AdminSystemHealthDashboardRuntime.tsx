import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import releaseIdentity from "../../../RELEASE.json";
import type { ApiRequestOptions, HttpMethod } from "../../lib/api";
import { formatRuntimeUptime, formatAdminInstalledVersion } from "../../lib/adminRuntimeEvidence";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { Button } from "../ui/Button";
import { TelegramEmptyState } from "../ui/telegram/TelegramEmptyState";
import { TelegramSectionRow } from "../ui/telegram/TelegramSectionRow";
import { TelegramStatusBadge } from "../ui/telegram/TelegramStatusBadge";
import { AdminSectionCard } from "./AdminSectionCard";
import {
  AdminSchedulerReport, schedulerAge, schedulerStatus,
  type SchedulerBackground, type SchedulerHistoryHours, type SchedulerNetwork,
} from "./AdminSchedulerReport";


type BasicHealth = { status?: string; ok?: boolean };
type DbHealth = {
  ok?: boolean;
  db?: { ok?: boolean; error?: string };
  schema?: { ok?: boolean; status?: string; missing?: string[]; schema?: string };
};
type RuntimeHealth = {
  ok?: boolean;
  backend?: { ok?: boolean };
  db?: { ok?: boolean; error?: string };
  installed_build?: { mode?: string; version?: string | null };
  background?: SchedulerBackground | null;
  network_collection?: SchedulerNetwork | null;
};
type RuntimeServices = {
  source:"vps_host"|"test_process";
  backend_uptime_sec:number|null;
  services:{name:string;state:string;restart_count:number;started_at:string|null}[];
};
type ProviderStatus = "working" | "not_configured" | "unchecked" | "access_error" | "rate_limit" | "timeout" | "network_error" | "invalid_response" | "unavailable";
type ProviderHealth = { status: ProviderStatus; checked_at: string | null };
type ProviderHealthSnapshot = { tonapi: ProviderHealth; toncenter: ProviderHealth };
type HealthSnapshot = {
  basic: BasicHealth | null;
  db: DbHealth | null;
  runtime: RuntimeHealth | null;
  services: RuntimeServices | null;
  providers: ProviderHealthSnapshot | null;
  updatedAt: string | null;
  error: string | null;
  loading: boolean;
};
type LinkedRequest = <T>(path: string, method: HttpMethod, options?: ApiRequestOptions) => Promise<T>;

type HealthRow = {
  key: string;
  label: string;
  ok: boolean | undefined;
  detail: string;
  statusLabel?: string;
};

const initialSnapshot: HealthSnapshot = {
  basic: null,
  db: null,
  runtime: null,
  services: null,
  providers: null,
  updatedAt: null,
  error: null,
  loading: true,
};

function humanStatus(ok: boolean | undefined): string {
  if (ok === true) return "Работает";
  if (ok === false) return "Требует внимания";
  return "Нет данных";
}

function runtimePath(hours?: SchedulerHistoryHours): string {
  return hours === undefined ? "/api/health/runtime" : `/api/health/runtime?history_hours=${hours}`;
}
async function loadHealthSnapshot(apiRequest: LinkedRequest, hours?: SchedulerHistoryHours): Promise<Omit<HealthSnapshot, "loading">> {
  const [basic, db, runtime, services, providers] = await Promise.allSettled([
    apiRequest<BasicHealth>("/api/health", "GET"),
    apiRequest<DbHealth>("/api/health/db", "GET"),
    apiRequest<RuntimeHealth>(runtimePath(hours), "GET"),
    apiRequest<RuntimeServices>("/admin/observability/runtime-services", "GET"),
    apiRequest<ProviderHealthSnapshot>("/admin/ton-credentials", "GET"),
  ]);
  const failed = [basic, db, runtime]
    .filter((item): item is PromiseRejectedResult => item.status === "rejected")
    .map((item) => adminUiErrorMessage(item.reason));
  return {
    basic: basic.status === "fulfilled" ? basic.value : null,
    db: db.status === "fulfilled" ? db.value : null,
    runtime: runtime.status === "fulfilled" ? runtime.value : null,
    services: services.status === "fulfilled" ? services.value : null,
    providers: providers.status === "fulfilled" ? providers.value : null,
    updatedAt: new Date().toISOString(),
    error: failed.length ? failed.join("; ") : null,
  };
}

function ProviderStatusRow({ label, provider }: { label: string; provider?: ProviderHealth }) {
  const labels: Record<ProviderStatus, string> = {
    working: "Работает", not_configured: "Не настроен", unchecked: "Нет данных",
    access_error: "Ошибка доступа", rate_limit: "Лимит запросов",
    timeout: "Нет ответа", network_error: "Нет связи",
    invalid_response: "Ошибка ответа", unavailable: "Ключ недоступен",
  };
  const state = provider?.status ?? "unchecked";
  const tone = state === "working" ? "connected" :
    state === "not_configured" || state === "unchecked" ? "neutral" : "warning";
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="min-w-0">
        <strong className="text-sm">{label}</strong>
        {provider?.checked_at ? <small className="block efhc-text-muted">
          {new Date(provider.checked_at).toLocaleString("ru-RU")}
        </small> : null}
      </div>
      <TelegramStatusBadge label={labels[state] ?? "Нет данных"} tone={tone} />
    </div>
  );
}

export function AdminSystemHealthDashboardRuntime({ refreshRevision = 0, credentialRevision = 0 }: { refreshRevision?: number; credentialRevision?: number }) {
  const apiRequest = useAdminLinkedTransport();
  const [snapshot, setSnapshot] = useState<HealthSnapshot>(initialSnapshot);
  const historySelection = useRef<SchedulerHistoryHours | undefined>(undefined);
  const [historyHours, setHistoryHours] = useState<SchedulerHistoryHours>();
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const generation = useRef(0);

  const refresh = useCallback(() => {
    const requestId = ++generation.current;
    setHistoryLoading(false); setHistoryError(null);
    setSnapshot((current) => ({ ...current, loading: true, error: null }));
    void loadHealthSnapshot(apiRequest, historySelection.current)
      .then((next) => {
        if (generation.current === requestId) setSnapshot({ ...next, loading: false });
      })
      .catch((error: unknown) => {
        if (generation.current === requestId) setSnapshot({ basic: null, db: null, runtime: null, services: null, providers: null, updatedAt: new Date().toISOString(), error: adminSafeLoadError(error), loading: false });
      });
  }, [apiRequest]);
  const selectHistory = useCallback((hours: SchedulerHistoryHours) => {
    const requestId = ++generation.current;
    historySelection.current = hours; setHistoryHours(hours);
    setHistoryLoading(true); setHistoryError(null);
    void apiRequest<RuntimeHealth>(runtimePath(hours), "GET")
      .then(runtime => {
        if (generation.current === requestId) setSnapshot(current => ({...current, runtime}));
      })
      .catch(reason => {if (generation.current === requestId) setHistoryError(adminSafeLoadError(reason));})
      .finally(()=>{if (generation.current === requestId) setHistoryLoading(false);});
  },[apiRequest]);

  useEffect(() => { refresh(); return () => { generation.current += 1; }; }, [refresh, refreshRevision, credentialRevision]);

  const rows = useMemo<HealthRow[]>(() => {
    // Application liveness is still fetched and aggregated above; OWNER
    // replaced only its visible card with the shared provider card.
    const dbOk = snapshot.db?.db?.ok === true || snapshot.runtime?.db?.ok === true;
    const schemaMissing = snapshot.db?.schema?.missing || [];
    const background = snapshot.runtime?.background;
    const age = background?.heartbeat_age_sec;
    const schedulerDetail = age == null ? "Нет подтверждённого завершения" : `Последнее завершение: ${schedulerAge(age)} назад.`;
    return [
      { key: "db", label: "База данных", ok: dbOk, detail: "Доступны ли актуальные данные пользователей, операций и настроек." },
      { key: "schema", label: "Структура базы", ok: snapshot.db?.schema?.ok, detail: schemaMissing.length ? `Не хватает объектов: ${schemaMissing.length}.` : "Ожидаемая структура базы на месте." },
      { key: "scheduler", label: "Фоновая обработка", ok: background?.ok ?? undefined, detail: schedulerDetail, statusLabel: schedulerStatus(background?.status) },
    ];
  }, [snapshot]);

  const versionValue = formatAdminInstalledVersion(
    snapshot.runtime?.installed_build,
    releaseIdentity.sfx_target_version,
    snapshot.loading,
    releaseIdentity.sfx_target_series,
  );

  return (
    <div className="space-y-4" data-admin-system-health-dashboard-runtime="simple-system-health" data-admin-system-owner-correction="owner-layout">
      <AdminSectionCard
        title="Карта состояния"
        centerActions
        actions={<Button variant="secondary" onClick={refresh} disabled={snapshot.loading}>{snapshot.loading ? "Проверка…" : "Проверить снова"}</Button>}
      >
        <div className="mb-3 flex items-center justify-between gap-3 rounded-xl border border-[color:var(--tg-hint)]/20 px-3 py-2"
          data-admin-system-installed-version data-admin-primitive="inset" data-owner-highlight="theme-highlight">
          <span className="text-sm efhc-text-muted">VERSION EFHC SFX</span>
          <strong className="tabular-nums">{versionValue}</strong>
        </div>
        <div className="efhc-admin-system-health-cards space-y-2" data-admin-primitive="list" data-admin-system-card-layout="withdrawal-card-layout">
          <div className="w-full rounded-2xl border border-[color:var(--tg-hint)]/20 bg-[var(--tg-secondary-bg)] px-3 py-2.5 efhc-admin-system-health-row grid gap-2" data-admin-ton-health>
            <ProviderStatusRow label="TON API" provider={snapshot.providers?.tonapi} />
            <ProviderStatusRow label="TON Center" provider={snapshot.providers?.toncenter} />
          </div>
          {rows.map((row) => (
            <TelegramSectionRow
              key={row.key}
              compact
              className="efhc-admin-system-health-row"
              title={row.label}
              subtitle={row.detail}
              rightSlot={<TelegramStatusBadge label={row.statusLabel ?? humanStatus(row.ok)} tone={row.ok === true ? "connected" : row.ok === false ? "warning" : "neutral"} />}
            />
          ))}
        </div>
        <div className="mt-3 grid gap-2 border-t border-[color:var(--tg-hint)]/20 pt-3">
          <div className="flex items-baseline justify-between gap-3">
            <span className="efhc-text-muted">Время работы процесса</span>
            <strong>{formatRuntimeUptime(snapshot.services?.backend_uptime_sec ?? null)}</strong>
          </div>
          {snapshot.services?.services?.length ? <>
            <small className="efhc-text-muted">Состояние контейнеров · при проверке</small>
            {snapshot.services.services.map(service => {
              const labels:Record<string,string> = {backend:"Backend",frontend:"Frontend",scheduler:"Scheduler",db:"PostgreSQL",proxy:"Прокси"};
              const states:Record<string,string> = {running:"Работает",restarting:"Перезапуск",exited:"Остановлен",paused:"Пауза",created:"Создан",dead:"Ошибка",removing:"Удаляется"};
              if (!labels[service.name] || !states[service.state]) return null;
              return <TelegramSectionRow key={service.name} compact title={labels[service.name]}
                subtitle={`Перезапуски: ${service.restart_count}${service.started_at ? " · Запуск: " + new Date(service.started_at).toLocaleString("ru-RU") : ""}`}
                rightSlot={<TelegramStatusBadge label={states[service.state]} tone={service.state === "running"?"connected":"warning"}/>} />;
            })}
          </> : <small className="efhc-text-muted">{snapshot.services?.source === "test_process" ? "TEST · состояние хоста недоступно" : "Состояние контейнеров недоступно"}</small>}
        </div>
        <div className="mt-3 text-center text-xs efhc-text-muted">Последняя проверка: {snapshot.updatedAt ? new Date(snapshot.updatedAt).toLocaleString() : "—"}</div>
      </AdminSectionCard>

      <AdminSchedulerReport background={snapshot.runtime?.background} network={snapshot.runtime?.network_collection}
        historyHours={historyHours} onHistory={selectHistory} historyLoading={historyLoading || snapshot.loading} historyError={historyError} />

      {snapshot.error ? <TelegramEmptyState title="Часть проверок не ответила" detail={snapshot.error} /> : null}
    </div>
  );
}
