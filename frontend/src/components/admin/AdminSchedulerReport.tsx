import React from "react";
import { AdminSectionCard } from "./AdminSectionCard";
import { AdminThemedSelect } from "./AdminThemedSelect";
import { TelegramStatusBadge } from "../ui/telegram/TelegramStatusBadge";

export type SchedulerJob = { name: string; status: string; error_code?: string | null };
type SchedulerCounts = Record<string, number | undefined>;
type SchedulerHistoryEntry = {
  started_at?: string | null; finished_at?: string | null; status: string;
  late_launch?: boolean | null; launch_delay_sec?: number | null;
  run_error_code?: string | null; counts?: SchedulerCounts; jobs?: SchedulerJob[];
};
export type SchedulerHistoryHours = 24 | 168 | 720;
export type SchedulerBackground = {
  ok?: boolean | null; status?: string; source?: string | null;
  expected_continuous?: boolean | null; last_started_at?: string | null;
  last_heartbeat?: string | null; heartbeat_age_sec?: number | null;
  next_due_at?: string | null; interval_sec?: number | null;
  stale_after_sec?: number | null; missed_launch?: boolean | null;
  last_pass_status?: string | null; run_error_code?: string | null;
  jobs_total?: number | null; jobs_ok?: number | null; jobs_failed?: number | null;
  jobs_skipped?: number | null; jobs_not_due?: number | null; jobs_backoff?: number | null;
  jobs?: SchedulerJob[] | null;
  history?: {
    hours: number; launches: number; ok: number; partial: number;
    idle: number; errors: number; open_or_unconfirmed: number;
    late_launches?: number | null; recent_attention: SchedulerHistoryEntry[];
    detail_limit?: number;
  } | null;
};
export type SchedulerNetwork = {
  providers?: {provider: string; status?: string; last_attempt_at?: string | null;
    last_verified_at?: string | null}[];
  vip_collection?: {provider: string; snapshot_at?: string | null;
    observed_through?: string | null} | null;
};
const JOB_NAMES: Record<string, string> = {
  check_ton_inbox: "Проверка TON Inbox", withdrawals_network_reconciliation: "Сверка выводов",
  check_vip_nft: "Проверка VIP NFT", archive_panels: "Архивация панелей",
  update_ranks: "Обновление рейтинга", tasks_autorestart: "Обновление заданий",
  ads_rotation: "Ротация рекламы", ads_reward_reconciliation: "Сверка наград рекламы",
  ads_revenue_importer: "Доход рекламы", reports_daily: "Суточные отчёты",
  journal_export_reserve_recovery: "Сверка экспорта журналов", financial_retention: "Хранение финансовой истории",
  economy_monthly: "Экономика за месяц", storage_database_size: "Размер базы данных",
  bot_daily_report: "Рассылка статистики", ranks: "Обновление рейтинга",
  economy: "Экономика за месяц", storage: "Размер базы данных",
  collection: "Наблюдение NFT", energy: "Генерация энергии", payout: "Сверка выводов",
  report: "Рассылка статистики", preview: "Предпросмотр статистики", ads_report: "Доход рекламы",
  vip_collection_observation: "Наблюдение VIP NFT", generate_energy: "Генерация энергии",
  daily_report_preview: "Предпросмотр статистики", ads_provider_report: "Доход рекламы",
};
export const SCHEDULER_PERIODS: readonly {hours: SchedulerHistoryHours; label: string}[] = [
  {hours:24,label:"24 ч"},{hours:168,label:"7 дней"},{hours:720,label:"30 дней"},
];

export function schedulerStatus(value?: string | null): string {
  switch(value) {
    case "ok": return "Работает";
    case "running": return "Выполняется";
    case "idle": return "Нет задач к запуску";
    case "partial": return "Есть сбои";
    case "error": return "Ошибка";
    case "missed_launch": return "Пропуск запуска";
    case "completion_unknown": return "Завершение не подтверждено";
    case "last_recorded": return "Последний сохранённый запуск";
    case "disabled": return "Выключен";
    case "failed": return "Ошибка";
    case "skipped": return "Пропущено";
    case "backoff": return "Ожидает повтора";
    case "not_due": return "Не наступил срок";
    default: return "Нет данных";
  }
}
function tone(status?: string | null): "connected" | "neutral" | "warning" {
  if (status === "ok") return "connected";
  if (["partial","error","failed","missed_launch","backoff"].includes(status ?? "")) return "warning";
  return "neutral";
}
export function schedulerDate(value?: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Date(value).toLocaleString("ru-RU");
}
export function schedulerAge(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "—";
  const n = Math.floor(seconds);
  if (n < 60) return `${n} сек.`;
  const minutes = Math.floor(n / 60);
  if (minutes < 60) return `${minutes} мин.`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} ч ${minutes % 60} мин.`;
  return `${Math.floor(hours / 24)} дн. ${hours % 24} ч`;
}
export function schedulerCount(value?: number | null): string {
  return value != null && Number.isSafeInteger(value) && value >= 0 ? String(value) : "—";
}
function Row({label,value}:{label:string;value:string}) {
  return <div className="flex items-start justify-between gap-3 min-w-0 text-sm">
    <span className="efhc-text-muted min-w-0">{label}</span>
    <strong className="text-right min-w-0 tabular-nums break-words">{value}</strong>
  </div>;
}
function JobList({jobs}:{jobs?:SchedulerJob[]|null}) {
  if (!jobs?.length) return <small className="efhc-text-muted">Нет подтверждённых результатов</small>;
  return <div className="space-y-2">{jobs.map(job=><div key={job.name} className="flex items-start justify-between gap-2 min-w-0">
    <span className="min-w-0 text-sm break-words">{JOB_NAMES[job.name] ?? job.name}
      {job.error_code ? <small className="block efhc-text-muted">{job.error_code}</small> : null}</span>
    <TelegramStatusBadge label={schedulerStatus(job.status)} tone={tone(job.status)} />
  </div>)}</div>;
}
export function AdminSchedulerReport({background,network,historyHours,onHistory,historyLoading,historyError}:{
  background?: SchedulerBackground | null; network?: SchedulerNetwork | null;
  historyHours?: SchedulerHistoryHours; onHistory:(hours:SchedulerHistoryHours)=>void;
  historyLoading:boolean; historyError?:string|null;
}) {
  const h=background?.history;
  return <AdminSectionCard title="Планировщик" actions={<TelegramStatusBadge label={schedulerStatus(background?.status)} tone={tone(background?.status)}/>}>
    <div className="space-y-3" data-admin-scheduler-report="true">
      <div className="grid gap-2">
        <Row label="Интервал" value={schedulerAge(background?.interval_sec)} />
        <Row label="Порог оповещения" value={schedulerAge(background?.stale_after_sec)}/>
        <Row label="Последний запуск" value={schedulerDate(background?.last_started_at)} />
        <Row label="Последнее завершение" value={schedulerDate(background?.last_heartbeat)} />
        <Row label="Следующий запланированный запуск" value={schedulerDate(background?.next_due_at)} />
        <Row label="Пропуск запуска" value={background?.missed_launch === true ? "Да" : background?.missed_launch === false ? "Нет" : "Не определён"} />
        {background?.run_error_code ? <Row label="Ошибка прохода" value={background.run_error_code}/> : null}
      </div>
      <div className="grid grid-cols-2 gap-2" data-admin-scheduler-counts="true">
        {[
          ["Всего задач",background?.jobs_total],["Выполнено",background?.jobs_ok],
          ["Ошибки",background?.jobs_failed],["Пропущено",background?.jobs_skipped],
          ["Не наступил срок",background?.jobs_not_due],["Ожидают повтора",background?.jobs_backoff],
        ].map(([label,value])=><div key={String(label)} className="rounded-xl border border-[color:var(--tg-hint)]/20 p-3 min-w-0">
          <small className="efhc-text-muted block">{label}</small><strong data-owner-highlight="theme-highlight" className="tabular-nums">{schedulerCount(value as number | null | undefined)}</strong>
        </div>)}
      </div>
      <details className="rounded-xl border border-[color:var(--tg-hint)]/20 p-3">
        <summary className="cursor-pointer">Результаты последнего завершённого прохода</summary>
        <div className="mt-3"><JobList jobs={background?.jobs} /></div>
      </details>
      <div className="grid gap-2 border-t border-[color:var(--tg-hint)]/20 pt-3">
        <strong>Сбор данных сети</strong>
        {["tonapi","toncenter"].map(provider=>{
          const item=network?.providers?.find(entry=>entry.provider===provider);
          return <div key={provider} className="grid gap-1">
            <div className="flex items-center justify-between gap-2">
              <strong>{provider==="tonapi"?"TON API":"TON Center"}</strong>
              <TelegramStatusBadge label={item?.status==="observed"?"Собрано":item?.status==="partial"?"Неполная проверка":"Нет данных"} tone={item?.status==="observed"?"connected":item?.status==="partial"?"warning":"neutral"}/>
            </div>
            <Row label="Последняя сохранённая проверка" value={schedulerDate(item?.last_attempt_at)}/>
            <Row label="Подтверждённый сбор" value={schedulerDate(item?.last_verified_at)}/>
          </div>;
        })}
        {network?.vip_collection ? <div className="grid gap-1">
          <strong>Наблюдение VIP NFT · TON Center</strong>
          <Row label="Снимок" value={schedulerDate(network.vip_collection.snapshot_at)}/>
          <Row label="Проверено по" value={schedulerDate(network.vip_collection.observed_through)}/>
        </div>:null}
      </div>
      <details className="rounded-xl border border-[color:var(--tg-hint)]/20 p-3">
        <summary className="cursor-pointer">История запусков и ошибок</summary>
        <div className="mt-3 grid gap-2">
          <AdminThemedSelect className="efhc-admin-scheduler-period" aria-label="Период журнала планировщика" value={historyHours ?? ""}
            disabled={historyLoading} onChange={event=>{
              const choice=SCHEDULER_PERIODS.find(item=>String(item.hours)===event.target.value);
              if(choice) onHistory(choice.hours);
            }}>
            <option value="" disabled>Выбрать период</option>
            {SCHEDULER_PERIODS.map(item=><option key={item.hours} value={item.hours}>{item.label}</option>)}
          </AdminThemedSelect>
          {historyLoading?<small role="status">Загрузка…</small>:null}
          {historyError?<p role="alert" data-admin-feedback="error">{historyError}</p>:null}
          {h && h.hours===historyHours ? <>
            <Row label="Запуски" value={schedulerCount(h.launches)}/>
            <Row label="Успешные" value={schedulerCount(h.ok)}/>
            <Row label="Частично выполненные" value={schedulerCount(h.partial)}/>
            <Row label="Без задач к запуску" value={schedulerCount(h.idle)}/>
            <Row label="Ошибки" value={schedulerCount(h.errors)}/>
            <Row label="Без подтверждения завершения" value={schedulerCount(h.open_or_unconfirmed)}/>
            <Row label="Запоздавшие запуски" value={schedulerCount(h.late_launches)}/>
            {h.recent_attention?.map((run,i)=><details key={`${run.started_at ?? ""}-${i}`} className="min-w-0 border-t border-[color:var(--tg-hint)]/20 py-2">
              <summary className="cursor-pointer text-sm">{schedulerDate(run.started_at)} · {schedulerStatus(run.status)}{run.late_launch?" · Запоздал":""}</summary>
              <div className="mt-2 grid gap-2"><Row label="Завершение" value={schedulerDate(run.finished_at)}/>
                {run.run_error_code?<Row label="Ошибка" value={run.run_error_code}/>:null}<JobList jobs={run.jobs}/></div>
            </details>)}
          </>:null}
        </div>
      </details>
    </div>
  </AdminSectionCard>;
}
