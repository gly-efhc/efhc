import React, { useEffect, useId, useState } from "react";
import { Modal } from "../ui/Modal";
import {
  adminCalendarCells, adminCalendarDateString, adminCalendarFirstDay,
  parseAdminCalendarDate, shiftAdminCalendarMonth, type AdminCalendarMonth,
} from "./adminCalendar";

type Props = {
  label: string;
  value: string;
  className?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
};

const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const monthFormat = new Intl.DateTimeFormat("ru-RU", { month: "long", year: "numeric", timeZone: "UTC" });

function calendarStart(value: string): AdminCalendarMonth {
  const selected = parseAdminCalendarDate(value);
  if (selected) return { year: selected.year, month: selected.month };
  const today = new Date();
  return { year: today.getFullYear(), month: today.getMonth() + 1 };
}

export function AdminDateField({ label, value, className, disabled, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(() => calendarStart(value));
  const listId = useId();
  const selected = parseAdminCalendarDate(value);
  const firstMonth = month.year === 1 && month.month === 1;
  const lastMonth = month.year === 9999 && month.month === 12;
  const days = adminCalendarCells(month);
  const activeDay = selected && selected.year === month.year && selected.month === month.month ? selected.day : 1;

  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);

  function choose(date: string) {
    if (disabled) return;
    setOpen(false);
    if (date !== value) onChange(date);
  }

  function navigateDays(event: React.KeyboardEvent<HTMLDivElement>) {
    const offsets: Record<string, number | undefined> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    const offset = offsets[event.key];
    if (offset === undefined && event.key !== "Home" && event.key !== "End") return;
    const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button[data-admin-calendar-day]"));
    const current = buttons.findIndex(button => button === document.activeElement);
    if (current < 0 || !buttons.length) return;
    const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 :
      Math.max(0, Math.min(buttons.length - 1, current + (offset ?? 0)));
    event.preventDefault();
    buttons[next]?.focus();
  }

  return <>
    <button type="button" className={`efhc-admin-themed-select-trigger efhc-admin-date-field ${className || ""}`}
      aria-label={label} aria-haspopup="dialog" aria-expanded={open && !disabled} aria-controls={open && !disabled ? listId : undefined}
      disabled={disabled} onClick={() => { setMonth(calendarStart(value)); setOpen(true); }}>
      <span className="efhc-admin-themed-select-label">{selected ? `${String(selected.day).padStart(2, "0")}.${String(selected.month).padStart(2, "0")}.${String(selected.year).padStart(4, "0")}` : "дд.мм.гггг"}</span>
      <span className="efhc-admin-themed-select-chevron" aria-hidden="true">⌄</span>
    </button>
    <Modal open={open && !disabled} title={label} surface="admin-select" onClose={() => setOpen(false)}>
      <div id={listId} className="efhc-admin-date-calendar" data-admin-primitive="modal">
        <div className="efhc-admin-date-calendar-navigation">
          <button type="button" className="efhc-admin-themed-select-option" aria-label="Предыдущий год" disabled={month.year === 1} onClick={() => setMonth(current => shiftAdminCalendarMonth(current, -12))}>«</button>
          <button type="button" className="efhc-admin-themed-select-option" aria-label="Предыдущий месяц" disabled={firstMonth} onClick={() => setMonth(current => shiftAdminCalendarMonth(current, -1))}>‹</button>
          <strong aria-live="polite">{monthFormat.format(adminCalendarFirstDay(month))}</strong>
          <button type="button" className="efhc-admin-themed-select-option" aria-label="Следующий месяц" disabled={lastMonth} onClick={() => setMonth(current => shiftAdminCalendarMonth(current, 1))}>›</button>
          <button type="button" className="efhc-admin-themed-select-option" aria-label="Следующий год" disabled={month.year === 9999} onClick={() => setMonth(current => shiftAdminCalendarMonth(current, 12))}>»</button>
        </div>
        <div className="efhc-admin-date-calendar-grid" role="group" aria-label={monthFormat.format(adminCalendarFirstDay(month))} onKeyDown={navigateDays}>
          {WEEKDAYS.map(day => <span className="efhc-admin-date-weekday" key={day} aria-hidden="true">{day}</span>)}
          {days.map((date, index) => {
            if (!date) return <span key={`empty-${index}`} aria-hidden="true" />;
            const dateValue = adminCalendarDateString(date.year, date.month, date.day);
            return <button type="button" key={dateValue} data-admin-calendar-day={date.day}
              className="efhc-admin-themed-select-option" aria-label={dateValue} aria-pressed={value === dateValue}
              data-modal-initial-focus={date.day === activeDay ? "true" : undefined}
              onClick={() => choose(dateValue)}>{date.day}</button>;
          })}
        </div>
        <button type="button" className="efhc-admin-themed-select-option" disabled={!value} onClick={() => choose("")}>Очистить</button>
      </div>
    </Modal>
  </>;
}
