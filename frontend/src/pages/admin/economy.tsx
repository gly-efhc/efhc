import React, { useContext, useEffect, useState } from "react";
import { AdminPage } from "../../components/admin/AdminPage";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";
import { LayoutContext } from "../../components/Layout";
import { Button } from "../../components/ui/Button";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { TelegramInfoBlock } from "../../components/ui/telegram/TelegramInfoBlock";
import { fitAdminLabel } from "../../components/admin/fitAdminLabel";
import { formatEconomyAmount } from "../../lib/adminEconomyAmount";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { ADMIN_REPORTS_ECONOMY_PATH, ADMIN_REPORTS_ECONOMY_MONTHLY_PATH, type AdminEconomyResponse, type AdminEconomyPeriod, type AdminEconomyClosedMonth, type AdminEconomyMonthlyResponse } from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError } from "../../lib/adminError";
import { useT } from "../../hooks/useT";
import styles from "../../styles/admin-economy.module.css";

const PERIODS: readonly { value: AdminEconomyPeriod; label: string }[] = [
  { value: "all", label: "История" },
  { value: "24h", label: "24 ч" },
  { value: "7d", label: "7 дней" },
  { value: "30d", label: "30 дней" },
];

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
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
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

function monthMetrics(month: AdminEconomyClosedMonth): readonly Metric[] {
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
    { label: "Резерв Банка на конец месяца", value: month.stock_reserve, unit: "EFHC" },
    { label: "Основные балансы на конец месяца", value: month.stock_users_main, unit: "EFHCm" },
    { label: "Бонусные обязательства на конец месяца", value: month.stock_users_bonus, unit: "EFHCb" },
    { label: "В обороте на конец месяца", value: month.stock_circulation, unit: "EFHC" },
    { label: "Сгенерировано на конец месяца", value: month.stock_generated_kwh, unit: "kWh" },
    { label: "Энергия к обмену на конец месяца", value: month.stock_pending_kwh, unit: "kWh" },
    { label: "Ожидает выплаты на конец месяца", value: month.stock_pending_held, unit: "EFHC" },
  ];
}

function MonthlyEconomy({ refreshRevision, isAdmin }: {
  refreshRevision: number;
  isAdmin: boolean;
}) {
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [data, setData] = useState<AdminEconomyMonthlyResponse | null>(null);
  const [before, setBefore] = useState<string | null>(null);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isAdmin) { setData(null); setSelected(""); setError(null); setLoading(false); return; }
    let active = true;
    setData(null); setError(null); setLoading(true);
    const path = before === null ? ADMIN_REPORTS_ECONOMY_MONTHLY_PATH
      : `${ADMIN_REPORTS_ECONOMY_MONTHLY_PATH}?before=${encodeURIComponent(before)}`;
    void adminApiRequest<AdminEconomyMonthlyResponse>(path, "GET", {}, "live")
      .then(result => {
        if (!active) return;
        setData(result);
        setSelected(value => result.months.some(month => month.month_start === value)
          ? value : result.months[0]?.month_start ?? "");
      }).catch(reason => {
        if (active) setError(adminSafeLoadError(reason, t));
      }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [isAdmin, before, refreshRevision, adminApiRequest, t]);

  if (!isAdmin) return null;
  const month = data?.months.find(row => row.month_start === selected);
  return <section className={styles.section} data-admin-economy-monthly="true">
    <h2>Динамика по месяцам</h2>
    {loading ? <LoadingIndicator /> : error ? <TelegramInfoBlock role="alert" description={error} /> : data ? <>
      {data.months.length > 0 ? <>
        <select className={styles.monthSelect} aria-label="Закрытый месяц"
          value={selected} onChange={event => setSelected(event.target.value)}>
          {data.months.map(row => <option value={row.month_start} key={row.month_start}>
            {new Intl.DateTimeFormat("ru-RU", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(row.month_start+"T00:00:00Z"))}
          </option>)}
        </select>
        {month && <>
          <MetricTable title="Изменения за закрытый месяц" rows={[
            { label: "Зачислено EFHCm", value: month.receipts_total, unit: "EFHCm" },
            { label: "Обмен энергии", value: month.generation_credited, unit: "EFHCm" },
            { label: "Выведено", value: month.withdrawals_paid, unit: "EFHC" },
          ]} />
          <details className={styles.monthlyDetails}>
            <summary>Полный месячный срез</summary>
            <p className={styles.hint}>Зафиксировано <DateLabel value={month.computed_at} />.
              {month.external_proof_coverage === "expired_possible" && " Часть исторических подтверждений могла истечь; показаны только доказанные суммы."}</p>
            <MetricTable title="Финансовый срез" rows={monthMetrics(month)} />
            <p className={styles.hint}>— нет точного подтверждения. Остатки показаны только при зафиксированном состоянии на границе месяца.</p>
          </details>
        </>}
      </> : <p className={styles.hint}>Нет закрытых срезов.</p>}
      {(before !== null || data.next_before !== null) && <div className={styles.monthNav}>
        {before !== null && <Button variant="secondary" onClick={() => setBefore(null)}>Последние месяцы</Button>}
        {data.next_before !== null && <Button variant="secondary" onClick={() => setBefore(data.next_before)}>Ранее</Button>}
      </div>}
    </> : null}
  </section>;
}

export default function AdminEconomyPage() {
  const ctx = useContext(LayoutContext);
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [period, setPeriod] = useState<AdminEconomyPeriod>("all");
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
      `${ADMIN_REPORTS_ECONOMY_PATH}?period=${period}`, "GET", {}, "live",
    ).then(result => {
      if (result.period !== period) throw new Error("ADMIN_ECONOMY_PERIOD_MISMATCH");
      if (active) setData(result);
    }).catch(reason => {
      if (active) setError(adminSafeLoadError(reason, t));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [ctx.isAdmin, period, refreshRevision, adminApiRequest, t]);

  const refresh = () => { setData(null); setError(null); setLoading(true); setRefreshRevision(value => value + 1); };
  return <AdminPage title="Экономика проекта" compactNavigation backHref="/admin"
    refreshBankSnapshot={false} onRefresh={refresh} refreshBusy={loading}>
    <div className={styles.root} data-admin-economy="true">
      <div role="group" aria-label="Период движения средств" className={styles.periods}>
        {PERIODS.map(option => <Button key={option.value} variant="secondary"
          aria-pressed={period === option.value} onClick={() => {
            if (period === option.value) return;
            setData(null); setError(null); setLoading(true); setPeriod(option.value);
          }}><span ref={fitAdminLabel}>{option.label}</span></Button>)}
      </div>
      {ctx.isAdmin !== true ? null : loading ? <LoadingIndicator /> : error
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
          <p className={styles.hint}>По сохранённым проводкам Банка; расчётный остаток не является историческим срезом.</p>
        </section>
        <section className={styles.section} data-admin-economy-flow="true">
          <h2>Операции за период</h2>
          <p className={styles.hint}>{data.period_start ? <>С <DateLabel value={data.period_start} /> по </> : "Сохранённая подтверждённая история · по "}
            <DateLabel value={data.as_of} /></p>
          {period === "all" && <p className={styles.hint}>Только подтверждённые суммы; полнота истории не гарантирована.{data.history_archived_through && <> Закрытые месяцы учтены до <DateLabel value={data.history_archived_through} /> (не включая границу); далее текущие подтверждённые операции.</>}</p>}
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

        <p className={styles.hint}>— нет подтверждённых данных.</p>
      </> : null}
      <MonthlyEconomy refreshRevision={refreshRevision} isAdmin={ctx.isAdmin === true} />
    </div>
  </AdminPage>;
}
