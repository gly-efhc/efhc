import React, { useContext, useEffect, useState } from "react";
import { LayoutContext } from "../Layout";
import { AdminSectionCard } from "./AdminSectionCard";
import { AdminDecimalText } from "./AdminDecimalText";
import { fitAdminLabel } from "./fitAdminLabel";
import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { getAdminDisplayProof, cachedAdminView } from "../../lib/adminViewState";
import { formatStorageBytes } from "../../lib/adminStorageStatus";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { ADMIN_STORAGE_STATUS_PATH, type AdminStorageStatusResponse,
  type AdminStorageGrowth, type AdminStorageVolume } from "../../lib/api/generated/adminSeams";
import { adminLinkedRequest } from "../../services/adminLinked.service";
import { adminSafeLoadError } from "../../lib/adminError";

function utcLabel(value: string): string {
  return new Date(value).toLocaleString("ru-RU", {timeZone:"UTC"}) + " UTC";
}
function Size({value, signed = false, decimal = false}: {value: string | null; signed?: boolean; decimal?:boolean}) {
  return <span ref={fitAdminLabel} title={value === null ? undefined : `${value} B`}>
    {value === null ? "—" : <AdminDecimalText value={formatStorageBytes(value,signed,decimal)} />}
  </span>;
}
function Row({label, children}: React.PropsWithChildren<{label:string}>) {
  return <div className="flex items-baseline justify-between gap-3 min-w-0">
    <span className="efhc-text-muted min-w-0">{label}</span>
    <strong className="text-right min-w-0">{children}</strong>
  </div>;
}
function Growth({label,data}: {label:string; data:AdminStorageGrowth | null}) {
  return <Row label={label}><span title={data ? `${utcLabel(data.from_observed_at)} — ${utcLabel(data.to_observed_at)}` : undefined}>
    <Size value={data?.delta_bytes ?? null} signed />
  </span></Row>;
}
function Forecast({label, value, reached}: {label:string;value:number|null;reached:boolean}) {
  return <Row label={label}>{reached ? "Достигнут" : value === null ? "—" : `≈ ${value.toLocaleString("ru-RU")} дн.`}</Row>;
}
function DiskRows({data}: {data:AdminStorageVolume|null}) {
  return <>
    <Row label="Всего"><Size value={data?.total_bytes ?? null}/></Row>
    <Row label="Занято"><Size value={data?.occupied_bytes ?? null}/></Row>
    <Row label="Свободно"><Size value={data?.available_bytes ?? null}/></Row>
    {data && data.reserved_bytes !== "0" ? <Row label="Резерв файловой системы"><Size value={data.reserved_bytes}/></Row> : null}
    {data ? <small className="efhc-text-muted">Срез SSD: {utcLabel(data.observed_at)}</small> : null}
  </>;
}
function TestDiskRows({data}: {data:AdminStorageStatusResponse}) {
  const size = data.database_bytes, capacity = data.database_capacity_bytes;
  const free = size !== null && capacity !== null ? String(BigInt(capacity)-BigInt(size)) : null;
  return <>
    <Row label="Всего"><Size value={capacity} decimal/></Row>
    <Row label="Занято"><Size value={size} decimal/></Row>
    <Row label="Свободно"><Size value={free} decimal/></Row>
  </>;
}
function DatabaseCapacity({data}: {data:AdminStorageStatusResponse|null}) {
  const bp = data?.database_usage_basis_points ?? null;
  if (!data || bp === null || data.database_capacity_bytes === null || data.database_level === null) {
    return <div className="grid gap-2 min-w-0" data-admin-storage-capacity="unavailable">
      <Row label="Ёмкость базы (всего)">—</Row>
      <Row label="Заполненность ёмкости базы">—</Row>
      <Forecast label="До 80%" value={null} reached={false}/>
      <Forecast label="До 90%" value={null} reached={false}/>
    </div>;
  }
  const label = data.database_level === "critical" ? "Критический уровень"
    : data.database_level === "warning" ? "Предупреждение" : "Норма";
  const tone = data.database_level === "critical" ? "text-red-300"
    : data.database_level === "warning" ? "text-amber-300" : "efhc-text-muted";
  const progressTone = data.database_level === "critical" ? "bg-red-400"
    : data.database_level === "warning" ? "bg-amber-400" : "bg-[var(--tg-button)]";
  return <div className="grid gap-2 min-w-0" data-admin-storage-capacity="database" data-admin-storage-capacity-source={data.database_capacity_source}>
    <Row label="Ёмкость базы (всего)"><Size value={data.database_capacity_bytes} decimal={data.database_capacity_source==="test_fixture"}/></Row>
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <span className="efhc-text-muted">Заполненность ёмкости базы</span>
      <strong><AdminDecimalText value={`${(bp/100).toFixed(2)}%`} /></strong>
    </div>
    <div role="progressbar" aria-label="Заполненность ёмкости базы" aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={bp/100} className="h-2 rounded-full bg-[var(--tg-hint)]/15 overflow-hidden">
      <div className={`h-full rounded-full ${progressTone}`} style={{width:`${bp/100}%`}} />
    </div>
    <div className="flex flex-wrap justify-between gap-2 text-xs">
      <span className={tone} data-storage-level={data.database_level}>{label}</span>
    </div>
    <Forecast label="До 80%" value={data.forecast_to_80_days} reached={bp>=8000}/>
    <Forecast label="До 90%" value={data.forecast_to_90_days} reached={bp>=9000}/>
  </div>;
}

type DatabaseRuntime = {
  current_connections:number|null; max_connections:number|null;
  active_queries:number|null; long_running_queries:number|null;
  waiting_locks:number|null;
};

function AdminDatabaseRuntime({refreshRevision}: {refreshRevision:number}) {
  const {isAdmin} = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const [snapshot,setSnapshot] = useState<{proof:object; data:DatabaseRuntime}|null>(null);
  useEffect(() => {
    setSnapshot(null);
    if (!isAdmin || !owner || !proof || cachedAdminView(owner) !== "allowed") return;
    const controller = new AbortController();
    void adminLinkedRequest<DatabaseRuntime>({
      path:"/admin/observability/database-runtime",method:"GET",
      options:{signal:controller.signal},
    }).then(data => {
      if (!controller.signal.aborted && getAdminDisplayProof(owner) === proof) setSnapshot({proof,data});
    }).catch(() => { /* No count is fabricated when unavailable. */ });
    return () => controller.abort();
  },[isAdmin,owner,proof,refreshRevision]);
  const data = proof && snapshot?.proof === proof ? snapshot.data : null;
  function count(value:number|null|undefined) {
    return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
      ? value.toLocaleString("ru-RU") : "—";
  }
  return <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3" data-admin-database-runtime>
    <strong>Нагрузка PostgreSQL</strong>
    <Row label="Соединения сервера">{count(data?.current_connections)} / {count(data?.max_connections)}</Row>
    <Row label="Активные запросы">{count(data?.active_queries)}</Row>
    <Row label="Запросы дольше 30 сек.">{count(data?.long_running_queries)}</Row>
    <Row label="Ожидают блокировки">{count(data?.waiting_locks)}</Row>
    <small className="efhc-text-muted">Запросы и блокировки — видимые сеансы текущей базы.</small>
  </div>;
}

export function AdminStorageStatusCard({refreshRevision}: {refreshRevision: number}) {
  const ctx = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const request = useAdminLinkedTransport();
  const [snapshot,setSnapshot] = useState<{proof:object; data:AdminStorageStatusResponse}|null>(null);
  const [error,setError] = useState<string|null>(null);
  const [loading,setLoading] = useState(false);
  useEffect(() => {
    if (ctx.isAdmin !== true || !owner || !proof) {
      setSnapshot(null); setError(null); setLoading(false); return;
    }
    let active = true;
    const current = () => active && getAdminDisplayProof(owner) === proof;
    setSnapshot(previous => previous?.proof === proof ? previous : null);
    setError(null); setLoading(true);
    void request<AdminStorageStatusResponse>(ADMIN_STORAGE_STATUS_PATH, "GET", {}, refreshRevision ? "display-refresh" : "page")
      .then(result => { if (current()) setSnapshot({proof,data:result}); })
      .catch(reason => { if (current()) setError(adminSafeLoadError(reason)); })
      .finally(() => { if (current()) setLoading(false); });
    return () => { active = false; };
  }, [ctx.isAdmin, owner, proof, request, refreshRevision]);
  if (ctx.isAdmin !== true) return null;
  const data = proof && snapshot?.proof === proof ? snapshot.data : null;
  const disk = data?.postgresql_storage ?? data?.application_storage ?? null;
  const stale = data && (error || cachedAdminView(owner) === "readonly");
  return <AdminSectionCard title="Хранилище данных">
    <div className="grid gap-4 min-w-0" data-admin-storage-status="true">
      {loading ? <small role="status" className="efhc-text-muted">{data ? "Обновление…" : "Проверка…"}</small> : null}
      {error && proof ? <p role="alert" data-admin-feedback="error">{error}</p> : null}
      {stale ? <small className="efhc-text-muted">Последний подтверждённый срез</small> : null}
      <div className="grid gap-2 min-w-0" data-admin-storage-section="database">
        <div className="flex items-baseline justify-between gap-3 min-w-0">
          <strong>PostgreSQL</strong><strong className="text-right"><Size value={data?.database_bytes ?? null}/></strong>
        </div>
        <Growth label="Рост за 24 ч" data={data?.growth_24h ?? null}/>
        <Growth label="Рост за 7 дней" data={data?.growth_7d ?? null}/>
        <Growth label="Рост за 30 дней" data={data?.growth_30d ?? null}/>
        <Row label="Среднесуточный рост"><Size value={data?.average_daily_growth_bytes ?? null} signed /></Row>
        {data ? <small className="efhc-text-muted">Срез базы: {utcLabel(data.observed_at)}</small> : null}
      </div>
      <AdminDatabaseRuntime refreshRevision={refreshRevision} />
      <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3" data-admin-storage-section="server">
        <div className="flex items-center justify-between gap-2">
          <strong>SSD сервера</strong>
          {data?.database_capacity_source==="test_fixture" ? <small data-admin-storage-test="true" className="efhc-text-muted">TEST</small> : null}
        </div>
        {data?.database_capacity_source==="test_fixture" ? <TestDiskRows data={data}/> : <DiskRows data={disk}/>}
        <DatabaseCapacity data={data}/>
      </div>
    </div>
  </AdminSectionCard>;
}
