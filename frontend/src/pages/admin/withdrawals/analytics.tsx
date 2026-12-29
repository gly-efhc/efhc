import React, { useContext, useEffect, useState } from "react";
import { AdminPage } from "../../../components/admin/AdminPage";
import { AdminSectionCard } from "../../../components/admin/AdminSectionCard";
import { LayoutContext } from "../../../components/Layout";
import { Button } from "../../../components/ui/Button";
import { LoadingIndicator } from "../../../components/ui/LoadingIndicator";
import { fitAdminLabel } from "../../../components/admin/fitAdminLabel";
import { AdminDecimalText } from "../../../components/admin/AdminDecimalText";
import { TelegramInfoBlock } from "../../../components/ui/telegram/TelegramInfoBlock";
import { useAdminLinkedTransport } from "../../../queries/useAdminLinkedTransport";
import {
  ADMIN_REPORTS_WITHDRAWALS_PATH,
  type AdminDomainReportResponse,
  type AdminPayoutAnalyticsOut,
} from "../../../lib/api/generated/adminSeams";
import { toScaledBigintDown } from "../../../lib/format";
import { adminSafeLoadError } from "../../../lib/adminError";
import { useT } from "../../../hooks/useT";
import styles from "../../../styles/admin-payout-analytics.module.css";

const PERIODS = [
  { hours: 24, bucket: "hour", label: "24 ч", shortLabel: "24 ч" },
  { hours: 168, bucket: "day", label: "7 дней", shortLabel: "7 д" },
  { hours: 720, bucket: "day", label: "30 дней", shortLabel: "30 д" },
  { hours: 2160, bucket: "day", label: "90 дней", shortLabel: "90 д" },
  { hours: 4320, bucket: "day", label: "180 дней", shortLabel: "180 д" },
] as const;
type Period = typeof PERIODS[number];

const D8 = /^\d+\.\d{8}$/;
function exactAmount(value: unknown): value is string {
  return typeof value === "string" && D8.test(value);
}

function validatedReport(
  report: AdminDomainReportResponse,
  period: Period,
): AdminPayoutAnalyticsOut {
  const data = report.payout_analytics;
  if (!report.ok || report.synthetic || report.domain !== "withdrawals" ||
      report.range_hours !== period.hours || !data ||
      !exactAmount(data.paid_total_efhc) || !exactAmount(data.pending_total_efhc) ||
      !Number.isFinite(Date.parse(data.period_end)) ||
      !Array.isArray(data.confirmed_paid_dynamics)) {
    throw new Error("ADMIN_PAYOUT_ANALYTICS_INVALID");
  }
  let last = -Infinity;
  let total = 0n;
  for (const point of data.confirmed_paid_dynamics) {
    const ts = Date.parse(point.bucket);
    if (!Number.isFinite(ts) || ts <= last || !exactAmount(point.amount_efhc)) {
      throw new Error("ADMIN_PAYOUT_ANALYTICS_INVALID");
    }
    last = ts;
    total += toScaledBigintDown(point.amount_efhc, 8);
  }
  if (total !== toScaledBigintDown(data.paid_total_efhc, 8)) {
    throw new Error("ADMIN_PAYOUT_ANALYTICS_INVALID");
  }
  return data;
}

function Amount({ value }: { value: string }) {
  return <span ref={fitAdminLabel} className={styles.amount}><AdminDecimalText value={`${value} EFHC`} /></span>;
}

export default function AdminPayoutAnalyticsPage() {
  const ctx = useContext(LayoutContext);
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [period, setPeriod] = useState<Period>(PERIODS[1]);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const [data, setData] = useState<AdminPayoutAnalyticsOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (ctx.isAdmin !== true) { setData(null); return; }
    let active = true;
    setData(null);
    setError(null);
    setLoading(true);
    void adminApiRequest<AdminDomainReportResponse>(
      `${ADMIN_REPORTS_WITHDRAWALS_PATH}?range_hours=${period.hours}&bucket=${period.bucket}`,
      "GET", {}, "live",
    ).then(result => {
      if (active) setData(validatedReport(result, period));
    }).catch(reason => {
      if (active) setError(adminSafeLoadError(reason, t));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [ctx.isAdmin, period, adminApiRequest, t, refreshRevision]);

  const max = (data?.confirmed_paid_dynamics ?? []).reduce(
    (value, point) => {
      const amount = toScaledBigintDown(point.amount_efhc, 8);
      return amount > value ? amount : value;
    }, 0n,
  );
  const fmt = new Intl.DateTimeFormat("ru-RU", period.bucket === "hour"
    ? { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
    : { timeZone: "UTC", day: "2-digit", month: "2-digit" });
  return <AdminPage title="Аналитика выплат" compactNavigation
    backHref="/admin/withdrawals" refreshBankSnapshot={false} onRefresh={() => setRefreshRevision(value => value + 1)} refreshBusy={loading}>
    <div className={styles.root} data-admin-payout-analytics="true">
      <div role="group" aria-label="Период выплат" className={styles.periods}>
        {PERIODS.map(option => <Button key={option.hours} variant="secondary"
          aria-label={option.label} aria-pressed={period.hours === option.hours} onClick={() => {
            if (period.hours !== option.hours) { setData(null); setError(null); setLoading(true); setPeriod(option); }
          }}>
          <span className={styles.fullLabel} aria-hidden="true">{option.label}</span>
          <span className={styles.shortLabel} aria-hidden="true">{option.shortLabel}</span>
        </Button>)}
      </div>
      {ctx.isAdmin !== true ? null : loading ? <LoadingIndicator /> : error ? <TelegramInfoBlock role="alert" description={error} /> : data ? <>
        <div className={styles.metrics}>
          <AdminSectionCard title="Выплачено за период">
            <Amount value={data.paid_total_efhc} />
          </AdminSectionCard>
          <AdminSectionCard title="Ожидает выплаты">
            <Amount value={data.pending_total_efhc} />
          </AdminSectionCard>
        </div>
        <AdminSectionCard title="Динамика выплат · UTC">
          {data.confirmed_paid_dynamics.length ? <div className={styles.series}>
            {data.confirmed_paid_dynamics.map(point => {
              const part = toScaledBigintDown(point.amount_efhc, 8);
              const ratio = max === 0n ? 0 : Number(part * 10000n / max) / 100;
              return <div key={point.bucket} className={styles.row}>
                <time dateTime={point.bucket}>{fmt.format(new Date(point.bucket))}</time>
                <Amount value={point.amount_efhc} />
                <div className={styles.track} aria-hidden="true">
                  <span style={{width: ratio + "%"}} />
                </div>
              </div>;
            })}
          </div> : <p>Нет подтверждённых выплат за выбранный период.</p>}
        </AdminSectionCard>
      </> : null}
    </div>
  </AdminPage>;
}
