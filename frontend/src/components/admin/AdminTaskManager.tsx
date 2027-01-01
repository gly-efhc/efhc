import React, { useContext, useEffect, useRef, useState } from "react";
import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { cachedAdminView, getAdminDisplayProof } from "../../lib/adminViewState";
import { formatStorageBytes } from "../../lib/adminStorageStatus";
import { adminLinkedRequest } from "../../services/adminLinked.service";
import { LayoutContext } from "../Layout";

type Memory = { total_bytes:string; used_bytes:string; available_bytes:string };
type ResourceSnapshot = {
  source:"vps_host"|"test_cgroup";
  observed_at:string|null; available:boolean;
  cpu_cores:number|null; cpu_percent:number|null;
  ram:Memory|null; swap:Memory|null;
};

const intervalMs = 5000;

function parseMemory(value:unknown):Memory|null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string,unknown>;
  const keys = ["total_bytes","used_bytes","available_bytes"] as const;
  if (keys.some(key => typeof row[key] !== "string" || !/^(0|[1-9]\d{0,18})$/.test(String(row[key])))) return null;
  const result:Memory = {total_bytes:String(row.total_bytes),used_bytes:String(row.used_bytes),available_bytes:String(row.available_bytes)};
  if (BigInt(result.total_bytes) !== BigInt(result.used_bytes) + BigInt(result.available_bytes)
      || BigInt(result.total_bytes) === 0n) return null;
  return result;
}

function parseSnapshot(value:unknown):ResourceSnapshot {
  if (!value || typeof value !== "object") throw new Error("RUNTIME_UNAVAILABLE");
  const row = value as Record<string,unknown>;
  if ((row.source !== "vps_host" && row.source !== "test_cgroup") || typeof row.available !== "boolean") {
    throw new Error("RUNTIME_UNAVAILABLE");
  }
  const finite = (item:unknown) => typeof item === "number" && Number.isFinite(item) && item >= 0 ? item : null;
  return {
    source:row.source, available:row.available,
    observed_at:typeof row.observed_at === "string" && Number.isFinite(Date.parse(row.observed_at)) ? row.observed_at : null,
    cpu_cores:finite(row.cpu_cores), cpu_percent:finite(row.cpu_percent),
    ram:parseMemory(row.ram), swap:parseMemory(row.swap),
  };
}

function Row({label, value}: {label:string;value:React.ReactNode}) {
  return <div className="flex items-baseline justify-between gap-3 min-w-0">
    <span className="efhc-text-muted min-w-0">{label}</span>
    <strong className="text-right tabular-nums">{value}</strong>
  </div>;
}
function percent(value:number|null):string {
  return value === null ? "—" : value.toLocaleString("ru-RU",{maximumFractionDigits:1}) + "%";
}
function MemoryRows({title, data, test}: {title:string;data:Memory|null;test:boolean}) {
  const used = data === null ? null : Number(BigInt(data.used_bytes)*1000n/BigInt(data.total_bytes))/10;
  return <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3">
    <strong>{title}</strong>
    <Row label="Всего" value={data ? formatStorageBytes(data.total_bytes) : "—"} />
    <Row label="Занято" value={data ? formatStorageBytes(data.used_bytes) : "—"} />
    <Row label={test ? "Доступно по лимиту" : "Доступно"} value={data ? formatStorageBytes(data.available_bytes) : "—"} />
    <Row label="Загрузка" value={percent(used)} />
  </div>;
}

export function AdminTaskManager() {
  const {isAdmin} = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const card = useRef<HTMLDetailsElement>(null);
  const abort = useRef<AbortController|null>(null);
  const physicallyVisible = useRef(false);
  const [expanded,setExpanded] = useState(false);
  const [inView,setInView] = useState(false);
  const [visible,setVisible] = useState(false);
  const [data,setData] = useState<ResourceSnapshot|null>(null);
  const [failed,setFailed] = useState(false);

  useEffect(() => {
    const update = () => {
      const shown = document.visibilityState === "visible";
      if (!shown) abort.current?.abort();
      setVisible(shown);
    };
    update();
    document.addEventListener("visibilitychange",update);
    const element = card.current;
    const observer = typeof IntersectionObserver !== "undefined" && element
      ? new IntersectionObserver(entries => {
          const showing = entries.some(entry => entry.isIntersecting);
          physicallyVisible.current = showing;
          if (!showing) abort.current?.abort();
          setInView(showing);
        }) : null;
    if (observer && element) observer.observe(element); else { physicallyVisible.current = true; setInView(true); }
    return () => {
      document.removeEventListener("visibilitychange",update);
      observer?.disconnect();
    };
  }, []);

  useEffect(() => {
    if (!expanded || !visible || !inView || !isAdmin || !owner || !proof ||
        cachedAdminView(owner) !== "allowed") {
      setData(null); setFailed(false); return;
    }
    let current = true;
    let timer:ReturnType<typeof setTimeout>|undefined;
    const active = () => current && physicallyVisible.current && card.current?.open === true &&
      document.visibilityState === "visible" &&
      getAdminDisplayProof(owner) === proof && cachedAdminView(owner) === "allowed";
    const poll = async () => {
      if (!active()) return;
      const started = performance.now();
      const controller = new AbortController();
      abort.current = controller;
      try {
        const result = await adminLinkedRequest<unknown>({
          path:"/admin/observability/runtime-resources", method:"GET",
          options:{signal:controller.signal},
        });
        if (active() && !controller.signal.aborted) {
          const next = parseSnapshot(result);
          setData(next); setFailed(!next.available);
        }
      } catch {
        if (active() && !controller.signal.aborted) {
          setData(null); setFailed(true);
        }
      } finally {
        if (abort.current === controller) abort.current = null;
        if (active() && !controller.signal.aborted) {
          timer = setTimeout(poll, Math.max(0, intervalMs-(performance.now()-started)));
        }
      }
    };
    setData(null); setFailed(false);
    void poll();
    return () => {
      current = false;
      if (timer !== undefined) clearTimeout(timer);
      abort.current?.abort(); abort.current = null;
    };
  }, [expanded,visible,inView,isAdmin,owner,proof]);

  return <details ref={card} className="efhc-admin-system-technical-details efhc-admin-section-card border border-[color:var(--tg-hint)]/20 bg-[var(--tg-secondary-bg)] p-4 shadow-sm"
    data-admin-primitive="section" data-eam-family="EAM-ADMIN-004" data-admin-task-manager onToggle={event => {
      const open = event.currentTarget.open;
      if (!open) abort.current?.abort();
      setExpanded(open);
    }}>
    <summary className="cursor-pointer text-sm font-semibold">Диспетчер задач</summary>
    {expanded ? <div className="mt-4 grid gap-3 min-w-0">
      <small className="efhc-text-muted">{data?.source === "test_cgroup" ? "TEST · контейнер" : data?.source === "vps_host" ? "RELEASE · VPS" : ""}</small>
      {failed ? <small role="status" className="efhc-text-muted">Измерения недоступны</small>
        : !data ? <small role="status" className="efhc-text-muted">Проверка…</small> : null}
      <div className="grid gap-2 min-w-0">
        <strong>CPU</strong>
        <Row label="Ядра" value={data?.cpu_cores?.toLocaleString("ru-RU",{maximumFractionDigits:3}) ?? "—"} />
        <Row label="Загрузка" value={percent(data?.cpu_percent ?? null)} />
      </div>
      <MemoryRows title="RAM" data={data?.ram ?? null} test={data?.source === "test_cgroup"} />
      {data?.swap ? <MemoryRows title="Swap" data={data.swap} test={data.source === "test_cgroup"} /> : null}
    </div> : null}
  </details>;
}
