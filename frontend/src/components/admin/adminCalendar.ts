export type AdminCalendarMonth = { year: number; month: number };
export type AdminCalendarDate = AdminCalendarMonth & { day: number };

export function adminCalendarMonthDays(year: number, month: number): number {
  if (month === 2) return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0) ? 29 : 28;
  return [4, 6, 9, 11].includes(month) ? 30 : 31;
}

export function parseAdminCalendarDate(value: string): AdminCalendarDate | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [year, month, day] = value.split("-").map(Number);
  if (year < 1 || year > 9999 || month < 1 || month > 12 ||
      day < 1 || day > adminCalendarMonthDays(year, month)) return null;
  return { year, month, day };
}

export function adminCalendarDateString(year: number, month: number, day: number): string {
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function shiftAdminCalendarMonth(current: AdminCalendarMonth, delta: number): AdminCalendarMonth {
  const index = Math.max(0, Math.min(9999 * 12 - 1, (current.year - 1) * 12 + current.month - 1 + delta));
  return { year: Math.floor(index / 12) + 1, month: index % 12 + 1 };
}

export function adminCalendarFirstDay(current: AdminCalendarMonth): Date {
  const date = new Date(0);
  date.setUTCHours(0, 0, 0, 0);
  date.setUTCFullYear(current.year, current.month - 1, 1);
  return date;
}

export function adminCalendarCells(current: AdminCalendarMonth): Array<AdminCalendarDate | null> {
  const first = (adminCalendarFirstDay(current).getUTCDay() + 6) % 7;
  const count = adminCalendarMonthDays(current.year, current.month);
  const cells = Array.from({ length: Math.ceil((first + count) / 7) * 7 }, (_, index) => {
    const day = index - first + 1;
    return day >= 1 && day <= count ? { ...current, day } : null;
  });
  return cells;
}
