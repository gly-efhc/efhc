import React, { useState } from "react";

import type { AdminRuntimeAlert, AdminRuntimeEvidence } from "../../lib/adminRuntimeEvidence";
import { Button } from "../ui/Button";

function alertLabel(alert: AdminRuntimeAlert): string {
  if (alert.id === "HTTP_5XX_RATIO_HIGH") return "Высокая доля ошибок сервера";
  if (alert.id === "HTTP_P95_LATENCY_HIGH") return "Увеличено время ответа";
  return alert.id ?? "Неизвестное предупреждение";
}

function alertValue(alert: AdminRuntimeAlert): string | null {
  if (alert.value === null) return null;
  if (alert.id === "HTTP_5XX_RATIO_HIGH")
    return `${(alert.value * 100).toLocaleString("ru-RU", {maximumFractionDigits: 2})}%`;
  if (alert.id === "HTTP_P95_LATENCY_HIGH")
    return `${alert.value.toLocaleString("ru-RU", {maximumFractionDigits: 2})} мс`;
  return null;
}

function environmentLabel(value: string | null): string {
  if (value === "prod") return "Рабочая среда";
  if (value === "local") return "Локальная среда";
  if (value === "stage" || value === "staging") return "Промежуточная среда";
  return value ?? "—";
}

export function AdminDiagnosticsTechnicalBoundaryPanel({ data }: {
  data: AdminRuntimeEvidence | null;
}) {
  const [copied, setCopied] = useState<string | null>(null);
  const alerts = data?.alerts ?? null;
  const sampleCount = data?.sampleCount ?? null;
  async function copyFinding(id: string) {
    try { await navigator.clipboard.writeText(id); setCopied(id); }
    catch { setCopied(null); }
  }
  return <>
    <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3">
      <strong>Предупреждения</strong>
      {data?.reportedOk === false ? <p role="alert" data-admin-feedback="error">Требуется внимание</p> : null}
      {alerts === null ? <span className="efhc-text-muted">Нет данных</span>
        : !alerts.length ? <span className="efhc-text-muted">
          {sampleCount === 0 || sampleCount === null
            ? "Нет наблюдений"
            : "Предупреждений не зарегистрировано"}
        </span> : alerts.map((alert, index) => (
          <div key={`${alert.id ?? "unknown"}-${index}`} className="grid gap-1 min-w-0">
            <div className="flex items-baseline justify-between gap-3">
              <span>{alertLabel(alert)}</span>
              <strong className="text-right">{alertValue(alert) ?? ""}</strong>
            </div>
            <small className={alert.severity === "critical" ? "text-red-300"
              : alert.severity === "warning" ? "text-amber-300" : "efhc-text-muted"}>
              {alert.severity === "critical" ? "Критично" : alert.severity === "warning"
                ? "Предупреждение" : alert.severity ?? "Статус не получен"}
            </small>
            {alert.id ? <div className="flex items-center justify-between gap-2 min-w-0">
              <small className="efhc-text-muted break-all">{alert.id}</small>
              <Button variant="secondary" onClick={() => { if (alert.id) void copyFinding(alert.id); }}>{copied === alert.id ? "Скопировано" : "Копировать"}</Button>
            </div> : null}
          </div>
        ))}
      {sampleCount !== null && sampleCount > 0 && sampleCount < 20 ? <small className="efhc-text-muted">
          Недостаточно наблюдений для всех пороговых проверок.
        </small> : null}
    </div>
    <div className="grid gap-2 min-w-0 border-t border-[color:var(--tg-hint)]/20 pt-3">
      <strong>Сборка приложения</strong>
      <div className="flex items-baseline justify-between gap-3 min-w-0">
        <span className="efhc-text-muted">Среда</span><strong className="text-right">{environmentLabel(data?.environment ?? null)}</strong>
      </div>
      <div className="grid gap-1 min-w-0">
        <span className="efhc-text-muted">Идентификатор сборки</span>
        <small className="break-all">{data?.buildSha ?? "—"}</small>
      </div>
      <div className="grid gap-1 min-w-0">
        <span className="efhc-text-muted">Отпечаток образа</span>
        <small className="break-all">{data?.imageDigest ?? "—"}</small>
      </div>
    </div>
  </>;
}
