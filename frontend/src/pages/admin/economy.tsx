import React, { useContext, useEffect, useRef, useState } from "react";
import { AdminPage } from "../../components/admin/AdminPage";
import { Modal } from "../../components/ui/Modal";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";
import { LayoutContext } from "../../components/Layout";
import { Button } from "../../components/ui/Button";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { TelegramInfoBlock } from "../../components/ui/telegram/TelegramInfoBlock";
import { fitAdminLabel } from "../../components/admin/fitAdminLabel";
import { formatEconomyAmount } from "../../lib/adminEconomyAmount";
import type { AdminEconomyYearResponse, EconomyYearReport, EconomyPeriodMetricValues } from "../../lib/adminEconomyYearReport";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { ADMIN_REPORTS_ECONOMY_PATH, ADMIN_REPORTS_ECONOMY_MONTHLY_PATH, type AdminEconomyResponse } from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { downloadNativeAdminLog } from "../../services/adminLogExport.service";
import { useT } from "../../hooks/useT";
import styles from "../../styles/admin-economy.module.css";


function Amount({ value, unit }: { value: string | null; unit: string }) {
  return value === null
    ? <span className={styles.unavailable} title="Нет подтверждённых данных" aria-label="Нет подтверждённых данных">—</span>
    : <span className={styles.amount} ref={fitAdminLabel} title={`${value} ${unit}`}><AdminDecimalText value={`${formatEconomyAmount(value)} ${unit}`} /></span>;
}

function LegacyGramAmount({ value }: { value: string | null }) {
  return value && value !== "0.00000000"
    ? <span className={styles.legacy}>Исторические поступления: <Amount value={value} unit="GRAM" /></span>
    : null;
}

function DateLabel({ value }: { value: string | null }) {
  if (value === null) return <span className={styles.unavailable}>—</span>;
  return <time dateTime={value}>{new Intl.DateTimeFormat("ru-RU", {
    timeZone: "UTC", day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).format(new Date(value))} UTC</time>;
}

type Metric = { label: string; value: string | null; unit: string };

function MetricTable({ title, rows }: { title: string; rows: readonly Metric[] }) {
  return <table className={styles.table}>
    <caption>{title}</caption>
    <colgroup><col className={styles.metricLabel} /><col /></colgroup>
    <tbody>{rows.map(row => <tr key={row.label}>
      <th scope="row">{row.label}</th>
      <td><Amount value={row.value} unit={row.unit} /></td>
    </tr>)}</tbody>
  </table>;
}

type MetricValues = EconomyPeriodMetricValues;

function monthMetrics(month: MetricValues): readonly Metric[] {
  return [
    { label: "Входящие GRAM", value: month.gram_paid, unit: "GRAM" },
    { label: "Входящие GRAM (8 знаков)", value: month.gram_legacy_paid, unit: "GRAM" },
    { label: "Входящие USDT", value: month.usdt_paid, unit: "USDT" },
    { label: "Входящие EFHC", value: month.efhc_paid, unit: "EFHC" },
    { label: "Зачислено за GRAM", value: month.gram_received, unit: "EFHCm" },
    { label: "Зачислено за USDT", value: month.usdt_received, unit: "EFHCm" },
    { label: "Зачислено за EFHC", value: month.efhc_received, unit: "EFHCm" },
    { label: "Всего зачислено", value: month.receipts_total, unit: "EFHCm" },
    { label: "VIP NFT · GRAM", value: month.vip_gram_paid, unit: "GRAM" },
    { label: "VIP NFT · GRAM (8 знаков)", value: month.vip_gram_legacy_paid, unit: "GRAM" },
    { label: "VIP NFT · USDT", value: month.vip_usdt_paid, unit: "USDT" },
    { label: "VIP NFT · EFHC", value: month.vip_efhc_paid, unit: "EFHC" },
    { label: "Выплачено", value: month.withdrawals_paid, unit: "EFHC" },
    { label: "Зачислено за обмен энергии", value: month.generation_credited, unit: "EFHCm" },
    { label: "Начислено бонусов", value: month.bonus_awarded, unit: "EFHCb" },
    { label: "Резерв Банка", value: month.stock_reserve, unit: "EFHC" },
    { label: "Основные балансы", value: month.stock_users_main, unit: "EFHCm" },
    { label: "Бонусные обязательства", value: month.stock_users_bonus, unit: "EFHCb" },
    { label: "В обороте", value: month.stock_circulation, unit: "EFHC" },
    { label: "Сгенерировано", value: month.stock_generated_kwh, unit: "kWh" },
    { label: "Энергия к обмену", value: month.stock_pending_kwh, unit: "kWh" },
    { label: "Ожидает выплаты", value: month.stock_pending_held, unit: "EFHC" },
    { label: "Общая масса", value: month.stock_actual_mass, unit: "EFHC" },
    { label: "Новые обязательства", value: month.stock_new_obligations, unit: "EFHCm" },
    { label: "Зафиксированные обязательства", value: month.stock_fixed_obligations, unit: "EFHCm" },
    { label: "Отклонение денежной массы", value: month.stock_integrity_delta, unit: "EFHC" },
    { label: "Потрачено на панели", value: month.stock_panel_spent, unit: "EFHC" },
    { label: "Обменено энергии", value: month.stock_converted_kwh, unit: "kWh" },
    { label: "Начальный остаток (расчётный)", value: month.bank_opening, unit: "EFHC" },
    { label: "Кредит", value: month.bank_credit, unit: "EFHC" },
    { label: "Дебет", value: month.bank_debit, unit: "EFHC" },
    { label: "Конечный остаток", value: month.bank_closing, unit: "EFHC" },
  ];
}


const YEARS = [2026, 2027, 2028, 2029] as const;
const MONTHS = ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"] as const;
type Selection = { year: number; month: string | null } | null;
type YearReport = EconomyYearReport;

function monthLabel(start: string) {
  return new Intl.DateTimeFormat("ru-RU", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(start+"T00:00:00Z"));
}

function PeriodPicker({ selection, today, onSelect }: {
  selection: Selection; today: string | null; onSelect: (value: Selection) => void;
}) {
  const [open, setOpen] = useState(false);
  const [year, setYear] = useState<number | null>(null);
  const selectedLabel = selection === null ? "Весь период"
    : selection.month === null ? String(selection.year) : monthLabel(selection.month);
  const todayYear = today?.slice(0, 4);
  const choose = (value: Selection) => { onSelect(value); setOpen(false); setYear(null); };
  return <>
    <button type="button" className={`efhc-admin-themed-select-trigger ${styles.monthSelect}`}
      aria-label="Период отчёта" aria-haspopup="dialog" aria-expanded={open}
      disabled={!today} onClick={() => { setYear(null); setOpen(true); }}>
      <span className="efhc-admin-themed-select-label">{selectedLabel}</span>
      <span className="efhc-admin-themed-select-chevron" aria-hidden="true">⌄</span>
    </button>
    <Modal surface="admin-select" open={open && Boolean(today)}
      onClose={() => setOpen(false)} title={year === null ? "Выбрать год" : String(year)}>
      <div data-admin-primitive="modal" data-admin-economy-period-picker="true" className={styles.picker}>
        {year === null ? <>
          <div className={styles.periodGrid} data-admin-economy-year-grid="true">
            {YEARS.map(item => <button type="button" key={item} className={styles.periodSquare}
              disabled={!todayYear || String(item) > todayYear}
              onClick={() => setYear(item)}>{item}</button>)}
          </div>
          <button type="button" className={styles.pickerAction} onClick={() => choose(null)}>Весь период</button>
        </> : <>
          <div className={styles.periodGrid} data-admin-economy-month-grid="true">
            {MONTHS.map(item => {
              const start = `${year}-${item}-01`;
              return <button type="button" key={item} className={styles.periodSquare}
                aria-label={monthLabel(start)} disabled={!today || start > today}
                onClick={() => choose({ year, month: start })}>{item}</button>;
            })}
          </div>
          <button type="button" className={styles.pickerAction}
            disabled={!today || `${year}-01-01` > today}
            onClick={() => choose({ year, month: null })}>Весь год</button>
          <button type="button" className={styles.pickerAction} onClick={() => setYear(null)}>← К годам</button>
        </>}
      </div>
    </Modal>
  </>;
}

function PeriodEconomy({ selection, report, isAdmin, refreshRevision }: {
  selection: NonNullable<Selection>; report: YearReport; isAdmin: boolean; refreshRevision: number;
}) {
  const t = useT();
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const exportRequest = useRef<AbortController | null>(null);
  const annual = selection.month === null;
  const month = report.periods.find(item => item.month_start === selection.month);
  const values = annual ? report.values : month?.values;
  const start = annual ? report.period_start : selection.month;
  const end = annual ? report.period_end : month?.period_end;
  const coverage = annual ? report.coverage : month?.coverage;
  const canExport = isAdmin && (annual ? report.periods.length > 0 : Boolean(month));
  const key: (name: keyof MetricValues) => string | null = name => values?.[name] ?? null;
  const stockAt = annual ? report.stock_as_of : month?.stock_as_of ?? null;
  const pendingAt = annual ? report.pending_as_of : month?.pending_as_of ?? null;
  const partial = annual && (report.partial_fields.length > 0 || report.missing_months.length > 0);
  const boundary = end && start && end > start ? new Date(Date.parse(end+"T00:00:00Z") - 86400000).toISOString().slice(0, 10) : null;
  useEffect(() => {
    setError(null); setExporting(false);
    return () => { exportRequest.current?.abort(); exportRequest.current = null; };
  }, [selection.year, selection.month, refreshRevision, isAdmin]);
  async function exportPeriod() {
    if (!canExport || exportRequest.current) return;
    const controller = new AbortController();
    exportRequest.current = controller;
    setExporting(true); setError(null);
    const stillCurrent = () => exportRequest.current === controller && !controller.signal.aborted;
    try {
      await downloadNativeAdminLog({
        scope: "economy_monthly", format: "xlsx", rows: "all",
        ...(selection.month === null ? { year: selection.year } : { month_start: selection.month }),
      }, { signal: controller.signal, stillCurrent });
    } catch (reason) {
      if (stillCurrent()) {
        const detail = reason instanceof Error ? reason.message : "";
        setError(detail.startsWith("ECONOMY_") ? "Отчёт за выбранный период недоступен." : adminUiErrorMessage(reason, t));
      }
    } finally {
      if (stillCurrent()) { exportRequest.current = null; setExporting(false); }
    }
  }
  return <>
    <section className={styles.section} data-admin-economy-current="true">
      <h2>Состояние экономики</h2>
      <div className={styles.overview} aria-label="Банковское состояние">
        <div><span>Резерв Банка</span><Amount value={key("stock_reserve")} unit="EFHC" /></div>
        <div><span>В обороте</span><Amount value={key("stock_circulation")} unit="EFHC" /></div>
      </div>
      <MetricTable title="Баланс и обязательства" rows={[
        { label: "Общая масса", value: key("stock_actual_mass"), unit: "EFHC" },
        { label: "EFHCm пользователей", value: key("stock_users_main"), unit: "EFHCm" },
        { label: "EFHCb пользователей", value: key("stock_users_bonus"), unit: "EFHCb" },
        { label: "Ожидает выплаты", value: key("stock_pending_held"), unit: "EFHC" },
        { label: "Новые обязательства", value: key("stock_new_obligations"), unit: "EFHCm" },
        { label: "Зафиксированные обязательства", value: key("stock_fixed_obligations"), unit: "EFHCm" },
        { label: "Отклонение денежной массы", value: key("stock_integrity_delta"), unit: "EFHC" },
      ]} />
      <MetricTable title="Панели и энергия" rows={[
        { label: "Потрачено на панели", value: key("stock_panel_spent"), unit: "EFHC" },
        { label: "Сгенерировано", value: key("stock_generated_kwh"), unit: "kWh" },
        { label: "Обменено энергии", value: key("stock_converted_kwh"), unit: "kWh" },
        { label: "В ожидании обмена", value: key("stock_pending_kwh"), unit: "kWh" },
      ]} />
      <p className={styles.hint}>Снимок Банка: <DateLabel value={stockAt} /></p>
      {pendingAt && pendingAt !== stockAt && <p className={styles.hint}>Ожидает выплаты: <DateLabel value={pendingAt} /></p>}
    </section>
    <section className={styles.section} data-admin-economy-statement="true">
      <MetricTable title="Движение Банка за выбранный период" rows={[
        { label: "Начальный остаток (расчётный)", value: key("bank_opening"), unit: "EFHC" },
        { label: "Кредит", value: key("bank_credit"), unit: "EFHC" },
        { label: "Дебет", value: key("bank_debit"), unit: "EFHC" },
        { label: "Конечный остаток", value: key("bank_closing"), unit: "EFHC" },
      ]} />
    </section>
    <section className={styles.section} data-admin-economy-flow="true">
      <h2>Операции за период</h2>
      {boundary ? <p className={styles.hint}>{start} — {boundary} UTC</p> : <p className={styles.hint}>Нет завершённых дней периода.</p>}
      {annual && <p className={styles.hint}>Доступно периодов: {report.periods.length}/{report.expected_months}</p>}
      {(partial || coverage === "expired_possible") && <p className={styles.hint}>Полнота истории не гарантирована. Показаны подтверждённые суммы.</p>}
      {!canExport && <p className={styles.hint}>Нет подтверждённых данных за выбранный период.</p>}
      <table className={styles.table}>
        <caption>Входящие платежи</caption>
        <colgroup><col className={styles.currency} /><col /><col /></colgroup>
        <thead><tr><th scope="col">Валюта</th><th scope="col">Оплачено</th><th scope="col">Зачислено EFHCm</th></tr></thead>
        <tbody>{(["gram", "usdt", "efhc"] as const).map(currency => <tr key={currency}>
          <th scope="row">{currency.toUpperCase()}</th>
          <td><Amount value={key(`${currency}_paid`)} unit={currency.toUpperCase()} />{currency === "gram" && <LegacyGramAmount value={key("gram_legacy_paid")} />}</td>
          <td><Amount value={key(`${currency}_received`)} unit="EFHCm" /></td>
        </tr>)}</tbody>
        <tfoot><tr><th scope="row" colSpan={2}>Всего зачислено</th><td><Amount value={key("receipts_total")} unit="EFHCm" /></td></tr></tfoot>
      </table>
      <table className={styles.table}>
        <caption>Продажа EFHC VIP NFT</caption>
        <colgroup><col className={styles.metricLabel} /><col /></colgroup>
        <thead><tr><th scope="col">Валюта</th><th scope="col">Оплачено</th></tr></thead>
        <tbody>{(["gram", "usdt", "efhc"] as const).map(currency => <tr key={currency}>
          <th scope="row">{currency.toUpperCase()}</th>
          <td><Amount value={key(`vip_${currency}_paid`)} unit={currency.toUpperCase()} />{currency === "gram" && <LegacyGramAmount value={key("vip_gram_legacy_paid")} />}</td>
        </tr>)}</tbody>
      </table>
      <MetricTable title="Выплаты, генерация и бонусы" rows={[
        { label: "Выплачено", value: key("withdrawals_paid"), unit: "EFHC" },
        { label: "Зачислено за обмен энергии", value: key("generation_credited"), unit: "EFHCm" },
        { label: "Начислено бонусов", value: key("bonus_awarded"), unit: "EFHCb" },
      ]} />
    </section>
    <section className={styles.section} data-admin-economy-monthly="true">
      <MetricTable title={annual ? "Изменения за год" : "Изменения за месяц"} rows={[
        { label: "Зачислено EFHCm", value: key("receipts_total"), unit: "EFHCm" },
        { label: "Обмен энергии", value: key("generation_credited"), unit: "EFHCm" },
        { label: "Выведено", value: key("withdrawals_paid"), unit: "EFHC" },
      ]} />
      {values && <details className={styles.monthlyDetails}>
        <summary>{annual ? "Полный годовой срез" : "Полный месячный срез"}</summary>
        {month && <p className={styles.hint}>Зафиксировано <DateLabel value={month.computed_at} />.
          {month.coverage === "expired_possible" && " Часть исторических подтверждений могла истечь."}</p>}
        <MetricTable title="Финансовый срез" rows={monthMetrics(values)} />
        {annual && report.periods.map(item => <MetricTable key={item.month_start}
          title={monthLabel(item.month_start)} rows={[
            { label: "Зачислено EFHCm", value: item.values.receipts_total, unit: "EFHCm" },
            { label: "Обмен энергии", value: item.values.generation_credited, unit: "EFHCm" },
            { label: "Выведено", value: item.values.withdrawals_paid, unit: "EFHC" },
          ]} />)}
      </details>}
      <Button variant="secondary" className="w-full min-w-0" data-admin-economy-monthly-export="true"
        disabled={exporting || !canExport} aria-busy={exporting}
        onClick={() => void exportPeriod()}>Скачать XLSX</Button>
      {error && <TelegramInfoBlock role="alert" description={error} />}
    </section>
  </>;
}

export default function AdminEconomyPage() {
  const ctx = useContext(LayoutContext);
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [selection, setSelection] = useState<Selection>(null);
  const [yearReport, setYearReport] = useState<YearReport | null>(null);
  const [yearLoading, setYearLoading] = useState(false);
  const [yearError, setYearError] = useState<string | null>(null);
  const selectedYear = selection?.year ?? null;
  const [refreshRevision, setRefreshRevision] = useState(0);
  const [data, setData] = useState<AdminEconomyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (ctx.isAdmin !== true) { setData(null); setError(null); setLoading(false); return; }
    let active = true;
    setData(null);
    setError(null);
    setLoading(true);
    void adminApiRequest<AdminEconomyResponse>(
      `${ADMIN_REPORTS_ECONOMY_PATH}?period=all`, "GET", {}, "live",
    ).then(result => {
      if (result.period !== "all") throw new Error("ADMIN_ECONOMY_PERIOD_MISMATCH");
      if (active) setData(result);
    }).catch(reason => {
      if (active) setError(adminSafeLoadError(reason, t));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [ctx.isAdmin, refreshRevision, adminApiRequest, t]);

  useEffect(() => {
    if (ctx.isAdmin !== true || selectedYear === null) { setYearReport(null); setYearError(null); setYearLoading(false); return; }
    let active = true;
    setYearReport(null); setYearError(null); setYearLoading(true);
    void adminApiRequest<AdminEconomyYearResponse>(
      `${ADMIN_REPORTS_ECONOMY_MONTHLY_PATH}?year=${selectedYear}`, "GET", {}, "live",
    ).then(result => {
      if (result.year_report?.year !== selectedYear) throw new Error("ADMIN_ECONOMY_PERIOD_MISMATCH");
      if (active) setYearReport(result.year_report);
    }).catch(reason => { if (active) setYearError(adminSafeLoadError(reason, t)); })
      .finally(() => { if (active) setYearLoading(false); });
    return () => { active = false; };
  }, [ctx.isAdmin, selectedYear, refreshRevision, adminApiRequest, t]);
  const today = data?.as_of && Number.isFinite(Date.parse(data.as_of))
    ? new Date(data.as_of).toISOString().slice(0, 10) : null;
  const refresh = () => { setData(null); setError(null); setLoading(true); setRefreshRevision(value => value + 1); };
  return <AdminPage title="Экономика проекта" compactNavigation backHref="/admin"
    refreshBankSnapshot={false} onRefresh={refresh} refreshBusy={loading || yearLoading}>
    <div className={styles.root} data-admin-economy="true">
      {ctx.isAdmin === true && <PeriodPicker selection={selection} today={today} onSelect={setSelection} />}
      {ctx.isAdmin !== true ? null : selection !== null
        ? yearLoading || yearReport?.year !== selectedYear && !yearError ? <LoadingIndicator />
          : yearError ? <TelegramInfoBlock role="alert" description={yearError} />
          : yearReport ? <PeriodEconomy selection={selection} report={yearReport} isAdmin={true} refreshRevision={refreshRevision} /> : null
        : loading ? <LoadingIndicator /> : error
        ? <TelegramInfoBlock role="alert" description={error} /> : data ? <>
        <section className={styles.section} data-admin-economy-current="true">
          <h2>Состояние экономики</h2>
          <div className={styles.overview} aria-label="Банковское состояние">
            <div><span>Резерв Банка</span><Amount value={data.snapshot.bank_reserve_efhc} unit="EFHC" /></div>
            <div><span>В обороте</span><Amount value={data.snapshot.circulation_efhc} unit="EFHC" /></div>
          </div>
          <MetricTable title="Баланс и обязательства" rows={[
            { label: "Общая масса", value: data.snapshot.actual_mass_efhc ?? null, unit: "EFHC" },
            { label: "EFHCm пользователей", value: data.snapshot.users_main_efhc, unit: "EFHCm" },
            { label: "EFHCb пользователей", value: data.snapshot.users_bonus_efhc, unit: "EFHCb" },
            { label: "Ожидает выплаты", value: data.withdrawals.pending_held_efhc, unit: "EFHC" },
            { label: "Новые обязательства", value: data.snapshot.new_obligations_efhcm ?? null, unit: "EFHCm" },
            { label: "Зафиксированные обязательства", value: data.snapshot.fixed_obligations_efhcm ?? null, unit: "EFHCm" },
            { label: "Отклонение денежной массы", value: data.snapshot.integrity_delta_efhc ?? null, unit: "EFHC" },
          ]} />
          <MetricTable title="Панели и энергия" rows={[
            { label: "Потрачено на панели", value: data.snapshot.panel_spent_efhc ?? null, unit: "EFHC" },
            { label: "Сгенерировано", value: data.generation.generated_kwh_total, unit: "kWh" },
            { label: "Обменено энергии", value: data.snapshot.converted_kwh ?? null, unit: "kWh" },
            { label: "В ожидании обмена", value: data.generation.pending_kwh, unit: "kWh" },
          ]} />
          <p className={styles.hint}>Снимок Банка: <DateLabel value={data.snapshot.as_of} /></p>
        </section>
        <section className={styles.section} data-admin-economy-statement="true">
          <MetricTable title="Движение Банка за выбранный период" rows={[
            { label: "Начальный остаток (расчётный)", value: data.bank_statement?.opening_efhc ?? null, unit: "EFHC" },
            { label: "Кредит", value: data.bank_statement?.credit_efhc ?? null, unit: "EFHC" },
            { label: "Дебет", value: data.bank_statement?.debit_efhc ?? null, unit: "EFHC" },
            { label: "Конечный остаток", value: data.bank_statement?.closing_efhc ?? null, unit: "EFHC" },
          ]} />
        </section>
        <section className={styles.section} data-admin-economy-flow="true">
          <h2>Операции за период</h2>
          <p className={styles.hint}>{data.period_start ? <>С <DateLabel value={data.period_start} /> по </> : "Сохранённая подтверждённая история · по "}
            <DateLabel value={data.as_of} /></p>
          <p className={styles.hint}>Полнота истории не гарантирована.</p>
          <table className={styles.table}>
            <caption>Входящие платежи</caption>
            <colgroup><col className={styles.currency} /><col /><col /></colgroup>
            <thead><tr><th scope="col">Валюта</th><th scope="col">Оплачено</th><th scope="col">Зачислено EFHCm</th></tr></thead>
            <tbody>{data.receipts.map(row => <tr key={row.currency}>
              <th scope="row">{row.currency}</th>
              <td><Amount value={row.paid} unit={row.currency} />{row.currency === "GRAM" && <LegacyGramAmount value={row.legacy_gram_paid_d8} />}</td>
              <td><Amount value={row.efhc_received} unit="EFHCm" /></td>
            </tr>)}</tbody>
            <tfoot><tr><th scope="row" colSpan={2}>Всего зачислено</th><td><Amount value={data.receipts_total_efhc_received} unit="EFHCm" /></td></tr></tfoot>
          </table>
          <table className={styles.table}>
            <caption>Продажа EFHC VIP NFT</caption>
            <colgroup><col className={styles.metricLabel} /><col /></colgroup>
            <thead><tr><th scope="col">Валюта</th><th scope="col">Оплачено</th></tr></thead>
            <tbody>{data.vip_income.map(row => <tr key={row.currency}>
              <th scope="row">{row.currency}</th>
              <td><Amount value={row.paid} unit={row.currency} />{row.currency === "GRAM" && <LegacyGramAmount value={row.legacy_gram_paid_d8} />}</td>
            </tr>)}</tbody>
          </table>
          <MetricTable title="Выплаты, генерация и бонусы" rows={[
            { label: "Выплачено", value: data.withdrawals.paid_efhc, unit: "EFHC" },
            { label: "Зачислено за обмен энергии", value: data.generation.credited_efhc, unit: "EFHCm" },
            { label: "Начислено бонусов", value: data.bonuses.awarded_efhcb, unit: "EFHCb" },
          ]} />
        </section>

      </> : null}
    </div>
  </AdminPage>;
}
