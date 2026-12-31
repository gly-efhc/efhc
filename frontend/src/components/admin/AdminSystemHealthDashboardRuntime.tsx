import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiRequestOptions, HttpMethod } from "../../lib/api";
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
  installed_build?: { mode?: string; version?: string | null; revision?: string | null };
  background?: SchedulerBackground | null;
  network_collection?: SchedulerNetwork | null;
};
type HealthSnapshot = {
  basic: BasicHealth | null;
  db: DbHealth | null;
  runtime: RuntimeHealth | null;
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
  updatedAt: null,
  error: null,
  loading: true,
};

function isOk(value: unknown): boolean {
  return value === true || value === "ok";
}

function humanStatus(ok: boolean | undefined): string {
  if (ok === true) return "Работает";
  if (ok === false) return "Требует внимания";
  return "Нет данных";
}

function runtimePath(hours?: SchedulerHistoryHours): string {
  return hours === undefined ? "/api/health/runtime" : `/api/health/runtime?history_hours=${hours}`;
}
async function loadHealthSnapshot(apiRequest: LinkedRequest, hours?: SchedulerHistoryHours): Promise<Omit<HealthSnapshot, "loading">> {
  const [basic, db, runtime] = await Promise.allSettled([
    apiRequest<BasicHealth>("/api/health", "GET"),
    apiRequest<DbHealth>("/api/health/db", "GET"),
    apiRequest<RuntimeHealth>(runtimePath(hours), "GET"),
  ]);
  const failed = [basic, db, runtime]
    .filter((item): item is PromiseRejectedResult => item.status === "rejected")
    .map((item) => adminUiErrorMessage(item.reason));
  return {
    basic: basic.status === "fulfilled" ? basic.value : null,
    db: db.status === "fulfilled" ? db.value : null,
    runtime: runtime.status === "fulfilled" ? runtime.value : null,
    updatedAt: new Date().toISOString(),
    error: failed.length ? failed.join("; ") : null,
  };
}

export function AdminSystemHealthDashboardRuntime({ refreshRevision = 0 }: { refreshRevision?: number }) {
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
        if (generation.current === requestId) setSnapshot({ basic: null, db: null, runtime: null, updatedAt: new Date().toISOString(), error: adminSafeLoadError(error), loading: false });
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

  useEffect(() => { refresh(); return () => { generation.current += 1; }; }, [refresh, refreshRevision]);

  const rows = useMemo<HealthRow[]>(() => {
    const appOk = isOk(snapshot.basic?.status) || snapshot.runtime?.backend?.ok === true;
    const dbOk = snapshot.db?.db?.ok === true || snapshot.runtime?.db?.ok === true;
    const schemaMissing = snapshot.db?.schema?.missing || [];
    const background = snapshot.runtime?.background;
    const age = background?.heartbeat_age_sec;
    const schedulerDetail = age == null ? "Нет подтверждённого завершения" : `Последнее завершение: ${schedulerAge(age)} назад.`;
    return [
      { key: "app", label: "Приложение", ok: appOk, detail: "Можно ли открыть и использовать основные функции Admin." },
      { key: "db", label: "База данных", ok: dbOk, detail: "Доступны ли актуальные данные пользователей, операций и настроек." },
      { key: "schema", label: "Структура базы", ok: snapshot.db?.schema?.ok, detail: schemaMissing.length ? `Не хватает объектов: ${schemaMissing.length}.` : "Ожидаемая структура базы на месте." },
      { key: "scheduler", label: "Фоновая обработка", ok: background?.ok ?? undefined, detail: schedulerDetail, statusLabel: schedulerStatus(background?.status) },
    ];
  }, [snapshot]);

  const build = snapshot.runtime?.installed_build;
  const version = build?.mode === "sfx" && typeof build.version === "string"
    && /^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$/.test(build.version)
    && build.version !== "0.0.0" ? build.version : null;
  const testRevision = build?.mode === "test" && typeof build.revision === "string"
    && /^[0-9a-f]{40}$/.test(build.revision) ? build.revision.slice(0, 8) : null;
  const versionLabel = version ? "VERSION · EFHC SFX"
    : build?.mode === "test" ? "VERSION · EFHC TEST" : "VERSION · EFHC";
  const versionValue = snapshot.loading ? "…" : version ?? testRevision ?? "—";

  return (
    <div className="space-y-4" data-admin-system-health-dashboard-runtime="simple-system-health" data-admin-system-owner-correction="owner-layout">
      <AdminSectionCard
        title="Карта состояния"
        centerActions
        actions={<Button variant="secondary" onClick={refresh} disabled={snapshot.loading}>{snapshot.loading ? "Проверка…" : "Проверить снова"}</Button>}
      >
        <div className="mb-3 flex items-center justify-between gap-3 rounded-xl border px-3 py-2"
          data-admin-system-installed-version data-admin-primitive="inset" data-owner-highlight="theme-highlight">
          <span className="text-sm efhc-text-muted">{versionLabel}</span>
          <strong className="tabular-nums">{versionValue}</strong>
        </div>
        <div className="efhc-admin-system-health-cards space-y-2" data-admin-primitive="list" data-admin-system-card-layout="withdrawal-card-layout">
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
        <div className="mt-3 text-center text-xs efhc-text-muted">Последняя проверка: {snapshot.updatedAt ? new Date(snapshot.updatedAt).toLocaleString() : "—"}</div>
      </AdminSectionCard>

      <AdminSchedulerReport background={snapshot.runtime?.background} network={snapshot.runtime?.network_collection}
        historyHours={historyHours} onHistory={selectHistory} historyLoading={historyLoading || snapshot.loading} historyError={historyError} />

      {snapshot.error ? <TelegramEmptyState title="Часть проверок не ответила" detail={snapshot.error} /> : null}
    </div>
  );
}
