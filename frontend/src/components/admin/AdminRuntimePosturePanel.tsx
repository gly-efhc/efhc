import React, { useContext, useEffect, useState } from "react";

import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { adminSafeLoadError } from "../../lib/adminError";
import {
  formatRuntimeCount,
  formatRuntimeLatency,
  formatRuntimeUptime,
  normalizeAdminRuntimeEvidence,
  type AdminRuntimeEvidence,
} from "../../lib/adminRuntimeEvidence";
import { getAdminDisplayProof } from "../../lib/adminViewState";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { LayoutContext } from "../Layout";
import { AdminDiagnosticsTechnicalBoundaryPanel } from "./AdminDiagnosticsTechnicalBoundaryPanel";

function Row({ label, value }: { label: string; value: string }) {
  return <div className="flex items-baseline justify-between gap-3 min-w-0">
    <span className="efhc-text-muted min-w-0">{label}</span>
    <strong className="text-right min-w-0 tabular-nums">{value}</strong>
  </div>;
}

export function AdminRuntimePosturePanel({ active = true }: { active?: boolean } = {}) {
  const ctx = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const request = useAdminLinkedTransport();
  const [snapshot, setSnapshot] = useState<{
    proof: object; data: AdminRuntimeEvidence;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!active || ctx.isAdmin !== true || !owner || !proof) {
      setSnapshot(null); setError(null); setLoading(false); return;
    }
    let current = true;
    const authorized = () => current && getAdminDisplayProof(owner) === proof;
    setSnapshot(null); setError(null); setLoading(true);
    void request<unknown>("/admin/observability/health", "GET", {}, "live")
      .then(result => {
        if (authorized()) setSnapshot({proof, data: normalizeAdminRuntimeEvidence(result)});
      })
      .catch(reason => { if (authorized()) setError(adminSafeLoadError(reason)); })
      .finally(() => { if (authorized()) setLoading(false); });
    return () => { current = false; };
  }, [active, ctx.isAdmin, owner, proof, request]);

  if (!active || ctx.isAdmin !== true || !owner || !proof) return null;
  const data = snapshot?.proof === proof ? snapshot.data : null;

  return (
    <section className="grid gap-4 min-w-0"
      data-admin-runtime-posture="cycle-1568"
      data-admin-runtime-critical={data?.alerts?.filter(item => item.severity === "critical").length}>
      {loading ? <small role="status" className="efhc-text-muted">Проверка…</small> : null}
      {error ? <p role="alert" data-admin-feedback="error">{error}</p> : null}
      <div className="grid gap-2 min-w-0">
        <strong>Работа сервера</strong>
        <Row label="Время работы процесса" value={formatRuntimeUptime(data?.uptimeSec ?? null)} />
        <Row label="Запросов с запуска" value={formatRuntimeCount(data?.totalRequests ?? null)} />
      </div>
      <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3">
        <strong>Запросы и время ответа</strong>
        <Row label="Запросов в последней выборке" value={formatRuntimeCount(data?.sampleCount ?? null)} />
        <Row label="Ответы 4xx (клиент)" value={formatRuntimeCount(data?.recent4xx ?? null)} />
        <Row label="Ответы 5xx (сервер)" value={formatRuntimeCount(data?.recent5xx ?? null)} />
        <Row label="Время ответа · медиана" value={formatRuntimeLatency(data?.latencyP50 ?? null)} />
        <Row label="Время 95% запросов" value={formatRuntimeLatency(data?.latencyP95 ?? null)} />
        <Row label="Время 99% запросов" value={formatRuntimeLatency(data?.latencyP99 ?? null)} />
        <Row label="Макс. время ответа" value={formatRuntimeLatency(data?.latencyMax ?? null)} />
        <small className="efhc-text-muted">Показатели ответов — по последней выборке процесса, не за сутки.</small>
      </div>
      <AdminDiagnosticsTechnicalBoundaryPanel data={data} />
      {data?.generatedAt ? <small className="efhc-text-muted">
        Срез: {new Date(data.generatedAt).toLocaleString("ru-RU", {timeZone:"UTC"})} UTC
      </small> : null}
    </section>
  );
}
