import React from "react";
import { Button } from "../ui/Button";
import { fitAdminLabel } from "./fitAdminLabel";
import styles from "../../styles/admin-withdrawals.module.css";

const STATUS_OPTIONS = [
  ["", "Все"],
  ["PENDING", "В ожидании"],
  ["PAID", "Выплачено"],
  ["REJECTED", "Отклонено"],
] as const;

type Props = {
  status: string;
  onStatusChange: (value: string) => void;
};

export function AdminWithdrawalsMobileDecisionPanel({ status, onStatusChange }: Props) {
  return (
    <div
      className={`grid min-w-0 gap-1 ${styles.statusControls}`}
      data-admin-withdrawal-controls="compact"
      data-admin-status-filter-layout="segmented-four"
      role="group"
      aria-label="Статус заявки"
    >
      {STATUS_OPTIONS.map(([value, label]) => (
        <Button
          key={value}
          className="min-w-0"
          variant={status === value ? "primary" : "secondary"}
          aria-pressed={status === value}
          onClick={() => onStatusChange(value)}
        >
          <span className={`efhc-admin-control-label ${styles.statusLabel}`} data-admin-withdraw-status-label="true" ref={fitAdminLabel}>{label}</span>
        </Button>
      ))}
    </div>
  );
}
