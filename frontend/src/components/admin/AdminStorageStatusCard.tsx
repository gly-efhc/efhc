import React, { useContext, useEffect, useState } from "react";
import { LayoutContext } from "../Layout";
import { AdminSectionCard } from "./AdminSectionCard";
import { AdminDecimalText } from "./AdminDecimalText";
import { fitAdminLabel } from "./fitAdminLabel";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { ADMIN_STORAGE_STATUS_PATH, type AdminStorageStatusResponse,
  type AdminStorageVolume } from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError } from "../../lib/adminError";

function byteLabel(value: string): string {
  const bytes = BigInt(value);
  const units = [
    [1024n ** 4n, "TiB"], [1024n ** 3n, "GiB"],
    [1024n ** 2n, "MiB"], [1024n, "KiB"],
  ] as const;
  for (const [unit, name] of units) {
    if (bytes >= unit) {
      const tenths = bytes * 10n / unit;
      return `${tenths / 10n}.${tenths % 10n} ${name}`;
    }
  }
  return `${bytes} B`;
}

function Size({value}: {value: string | null}) {
  return <span ref={fitAdminLabel} title={value === null ? undefined : `${value} B`}>
    {value === null ? "—" : <AdminDecimalText value={byteLabel(value)} />}
  </span>;
}

function StorageVolume({title, data}: {title: string; data: AdminStorageVolume | null}) {
  const label = data?.level === "critical" ? "Критический уровень"
    : data?.level === "warning" ? "Предупреждение"
    : data?.level === "normal" ? "Норма" : "Недоступно";
  const tone = data?.level === "critical" ? "text-red-300"
    : data?.level === "warning" ? "text-amber-300" : "efhc-text-muted";
  return <div className="grid gap-2 min-w-0" data-admin-storage-source={data?.source || "unavailable"}>
    <div className="flex flex-wrap justify-between gap-2">
      <strong>{title}</strong>
      <span className={tone} data-storage-level={data?.level || "unknown"}>{label}</span>
    </div>
    {data ? <>
      <div role="progressbar" aria-label={title} aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={data.usage_basis_points/100}
        className="h-2 rounded-full bg-[var(--tg-hint)]/15 overflow-hidden">
        <div className={`h-full rounded-full ${data.level==="critical"?"bg-red-400":data.level==="warning"?"bg-amber-400":"bg-[var(--tg-button)]"}`}
          style={{width: `${data.usage_basis_points/100}%`}} />
      </div>
      <div className="flex justify-between gap-2 text-xs">
        <span>Занято: {(data.usage_basis_points/100).toFixed(2)}%</span>
        <span>Доступно: <Size value={data.available_bytes} /></span>
      </div>
      <div className="grid grid-cols-2 gap-2 text-xs">
        <span>Всего: <Size value={data.total_bytes} /></span>
        <span>Занято: <Size value={data.occupied_bytes} /></span>
      </div>
      {data.reserved_bytes !== "0" ? <small className="efhc-text-muted">Резерв файловой системы: <Size value={data.reserved_bytes} /></small> : null}
      <small className="efhc-text-muted">Срез: {new Date(data.observed_at).toLocaleString("ru-RU",{timeZone:"UTC"})} UTC</small>
    </> : <small className="efhc-text-muted">Нет подтверждённых данных.</small>}
  </div>;
}

export function AdminStorageStatusCard({refreshRevision}: {refreshRevision: number}) {
  const ctx = useContext(LayoutContext);
  const request = useAdminLinkedTransport();
  const [data, setData] = useState<AdminStorageStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (ctx.isAdmin !== true) { setData(null); setError(null); setLoading(false); return; }
    let active = true;
    setData(null); setError(null); setLoading(true);
    void request<AdminStorageStatusResponse>(ADMIN_STORAGE_STATUS_PATH, "GET", {}, "live")
      .then(result => { if (active) setData(result); })
      .catch(reason => { if (active) setError(adminSafeLoadError(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [ctx.isAdmin, request, refreshRevision]);
  if (ctx.isAdmin !== true) return null;
  return <AdminSectionCard title="Хранилище данных" subtitle="80% — предупреждение · 90% — критический уровень">
    <div className="grid gap-4 min-w-0" data-admin-storage-status="true">
      {loading ? <p role="status">Проверка…</p> : error ? <p role="alert">{error}</p> : null}
      <div className="flex justify-between gap-2">
        <strong>Размер базы PostgreSQL</strong><Size value={data?.database_bytes ?? null} />
      </div>
      {data?.runtime_kind === "render" ? <StorageVolume title="Файловая система приложения — Render" data={data.render_application} /> : null}
      <StorageVolume title="SSD PostgreSQL" data={data?.postgresql_storage ?? null} />
      {data?.runtime_kind === "render" ? <small className="efhc-text-muted">Физический диск управляемой базы данных недоступен. Показатель Render не является квотой Neon.</small> : null}
    </div>
  </AdminSectionCard>;
}
