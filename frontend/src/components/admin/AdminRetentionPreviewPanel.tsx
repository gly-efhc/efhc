import React, { useContext, useEffect, useState } from "react";
import { LayoutContext } from "../Layout";
import { Button } from "../ui/Button";
import { AdminSectionCard } from "./AdminSectionCard";
import { AdminDecimalText } from "./AdminDecimalText";
import { adminSafeLoadError } from "../../lib/adminError";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import {
  ADMIN_RETENTION_PREVIEW_PATH,
  type AdminRetentionPreviewResponse,
  type RetentionHistoryTable,
} from "../../lib/api/generated/adminSeams";

const labels: Record<RetentionHistoryTable["name"], string> = {
  efhc_transfers_log: "Транзакции EFHC",
  payment_intents: "Платёжные намерения",
  shop_orders: "Заказы магазина",
  withdraw_requests: "Заявки на вывод",
  withdraw_outcome_events: "Результаты вывода",
  ton_inbox_logs: "Входящие операции TON",
};
function byteLabel(value: string): string {
  const n = BigInt(value);
  for (const [unit, label] of [
    [1024n ** 4n, "TiB"], [1024n ** 3n, "GiB"],
    [1024n ** 2n, "MiB"], [1024n, "KiB"],
  ] as const) {
    if (n >= unit) {
      const tenth = n * 10n / unit;
      return `${tenth / 10n}.${tenth % 10n} ${label}`;
    }
  }
  return `${n} B`;
}
function Size({value}: {value: string | null}) {
  return <span title={value === null ? undefined : `${value} B`}>
    {value === null ? "—" : <AdminDecimalText value={byteLabel(value)} />}
  </span>;
}

export function AdminRetentionPreviewPanel() {
  const {isAdmin} = useContext(LayoutContext);
  const request = useAdminLinkedTransport();
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<AdminRetentionPreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open || isAdmin !== true) {
      setData(null); setError(null); setLoading(false); return;
    }
    let active = true;
    setData(null); setError(null); setLoading(true);
    void request<AdminRetentionPreviewResponse>(
      ADMIN_RETENTION_PREVIEW_PATH, "GET", {}, "live",
    ).then(result => { if (active) setData(result); })
      .catch(reason => { if (active) setError(adminSafeLoadError(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open, isAdmin, request]);
  if (isAdmin !== true) return null;

  return <AdminSectionCard title="Аварийное хранение">
    <Button className="w-full" variant="secondary"
      aria-expanded={open} aria-controls="admin-retention-preview"
      onClick={() => setOpen(current => !current)}>
      {open ? "Закрыть" : "Аварийная очистка"}
    </Button>
    {open ? <div id="admin-retention-preview" className="grid gap-3 min-w-0 mt-3"
      data-admin-retention-preview>
      <p>Расширить SSD или перенести PostgreSQL на отдельный том — безопасный
        способ сохранить финансовую историю. Автоочистка отключена.</p>
      {loading ? <p role="status">Проверка…</p> : null}
      {error ? <p role="alert" data-admin-feedback="error">{error}</p> : null}
      {data ? <>
        <div className="flex justify-between gap-2">
          <strong>Размер базы PostgreSQL</strong><Size value={data.storage.database_bytes} />
        </div>
        <div className="flex justify-between gap-2">
          <span>Заполненность ёмкости базы{data.storage.database_capacity_source==="test_fixture" ? " (TEST)" : ""}</span>
          <span>{data.storage.database_usage_basis_points !== null
            ? `${(data.storage.database_usage_basis_points / 100).toFixed(2)}%`
            : "Недоступно"}</span>
        </div>
        {data.storage.postgresql_storage ? <small className="efhc-text-muted">
          Свободно на диске базы: <Size value={data.storage.postgresql_storage.available_bytes}/>
        </small> : data.storage.database_capacity_source==="test_fixture" &&
          data.storage.database_capacity_bytes!==null && data.storage.database_bytes!==null ? <small className="efhc-text-muted">
          Свободно (TEST): <Size value={String(BigInt(data.storage.database_capacity_bytes)-BigInt(data.storage.database_bytes))}/>
        </small> : data.storage.application_storage ? <small className="efhc-text-muted">
          Свободно на диске приложения: <Size value={data.storage.application_storage.available_bytes}/>
        </small> : null}
        <p className="text-xs efhc-text-muted">Граница 370 дней: {new Date(data.cutoff_at)
          .toLocaleString("ru-RU", {timeZone:"UTC"})} UTC. Возраст записи не означает право удаления.</p>
        <div className="grid gap-2" aria-label="Финансовая история">
          {data.tables.map(row => <div key={row.name} className="grid gap-1 min-w-0">
            <div className="flex justify-between gap-2">
              <strong>{labels[row.name]}</strong><Size value={row.total_bytes}/>
            </div>
            <div className="flex flex-wrap justify-between gap-1 text-xs">
              <span>Возраст ≥ 370 дн.: {row.age_count_state === "exact"
                ? row.age_candidate_count
                : row.age_count_state === "bounded"
                  ? `более ${data.age_count_limit}` : "Не подсчитано"}</span>
              <span>Таблица: <Size value={row.table_bytes}/> · индексы: <Size value={row.indexes_bytes}/></span>
            </div>
            <small className="efhc-text-muted">Основные данные: <Size value={row.heap_bytes}/>
              {" · "}TOAST входит в таблицу: <Size value={row.toast_bytes}/></small>
          </div>)}
        </div>
        <div className="flex justify-between gap-2">
          <strong>Разрешено очистить</strong>
          <strong>{data.safe_eligible_count} · <Size value={data.safe_eligible_bytes}/></strong>
        </div>
        <p className="efhc-text-muted text-sm">Безопасных данных для удаления пока
          не подтверждено. Выгрузка и подтверждение будут доступны только для
          доказанной партии с сохранением финансовой истории. Очистка не запускается.</p>
      </> : null}
    </div> : null}
  </AdminSectionCard>;
}
