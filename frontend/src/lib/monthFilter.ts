/** The Month filter: a quick way to set From / To to one calendar month. Pure functions; dates are ISO "YYYY-MM-DD" strings and are never
 * built from the current date - the months offered come only from the run's own first and last date (CLAUDE.md rule 8). */

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

const pad = (n: number) => String(n).padStart(2, "0");
const lastDay = (year: number, month: number) => new Date(Date.UTC(year, month, 0)).getUTCDate(); // month is 1-12

export type MonthOption = { value: string; label: string };

/** The March that closes the financial year the run's last date falls in (the last date's own month when that is March). Derived, never typed. */
function yearEnd(to: string): { y: number; m: number } {
  const y = Number(to.slice(0, 4));
  const m = Number(to.slice(5, 7));
  return { y: m <= 3 ? y : y + 1, m: 3 };
}

/** Every month from the run's first date to the end of its financial year (the following March), oldest first, value "YYYY-MM". The months after the
 * run's last date are offered so they can be chosen before their data arrives (the screens then say the period is not reconciled yet).
 * Empty when either date is missing or out of order. */
export function monthOptions(from: string, to: string): MonthOption[] {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from ?? "") || !/^\d{4}-\d{2}-\d{2}$/.test(to ?? "") || from > to) return [];
  let y = Number(from.slice(0, 4));
  let m = Number(from.slice(5, 7));
  const end = yearEnd(to);
  const endY = end.y;
  const endM = end.m;
  const out: MonthOption[] = [];
  while (y < endY || (y === endY && m <= endM)) {
    out.push({ value: `${y}-${pad(m)}`, label: `${MONTHS[m - 1]} ${y}` });
    m += 1;
    if (m > 12) {
      m = 1;
      y += 1;
    }
  }
  return out;
}

/** From / To for a month, clamped to the run's own range so a part-loaded month (April starts later, November ends mid-month) never reaches outside it. */
export function monthRange(value: string, from: string, to: string): { date_from: string; date_to: string } | null {
  if (!/^\d{4}-\d{2}$/.test(value ?? "")) return null;
  const y = Number(value.slice(0, 4));
  const m = Number(value.slice(5, 7));
  const start = `${value}-01`;
  const end = `${value}-${pad(lastDay(y, m))}`;
  // a month entirely after the run is the whole calendar month (nothing loaded to clamp it to); a month the run covers only in part is clamped
  if (start > to) return { date_from: start, date_to: end };
  const date_from = start < from ? from : start;
  const date_to = end > to ? to : end;
  return date_from <= date_to ? { date_from, date_to } : null;
}

/** What the Month box shows for the dates currently in From / To: the month they cover exactly, "" when they are the run's whole range
 * (or both empty = the whole range), and "custom" for anything else - so the box never claims a month the dates do not match. */
export function selectedMonth(dateFrom: string, dateTo: string, from: string, to: string): string {
  if (!dateFrom && !dateTo) return "";
  if (dateFrom === from && dateTo === to) return "";
  for (const o of monthOptions(from, to)) {
    const r = monthRange(o.value, from, to);
    if (r && r.date_from === dateFrom && r.date_to === dateTo) return o.value;
  }
  return "custom";
}
