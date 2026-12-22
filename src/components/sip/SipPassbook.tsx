import { useState } from "react";
import { ArrowDown, ArrowUp, Gift, Minus, Undo2 } from "lucide-react";
import { useT, getCalendar } from "@/i18n";
import { bsMonthName, currencyPrefix, fmtMoney, fmtMonthYear, toBS } from "@/i18n/format";
import type { SipFund, SipRow } from "@/services/sipApi";
import { cn } from "@/lib/utils";

const MONTHS = Array.from({ length: 12 }, (_, i) => i);

const units2 = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: 2 });

/** Year and 0-based month in the date system the user chose (BS or AD). */
const monthOf = (d: string | Date): { year: number; month: number } | null => {
  const date = new Date(d);
  if (Number.isNaN(date.getTime())) return null;
  if (getCalendar() === "ad") return { year: date.getFullYear(), month: date.getMonth() };
  const bs = toBS(date);
  return bs ? { year: bs.year, month: bs.month } : null;
};

const monthName = (i: number) =>
  getCalendar() === "ad" ? fmtMonthYear(new Date(2024, i, 15)).replace(/\s*\d+$/, "") : bsMonthName(i);

interface MonthEntry {
  key: string;
  year: number;
  month: number;
  count: number;
  paid: number;
  units: number;
  /** Units times the NAV paid, without the statement charge. null when a NAV is missing. */
  navCost: number | null;
  dividendUnits: number;
  soldUnits: number;
  soldAmount: number;
  /** What this month's bought units are worth at the latest NAV, minus what was paid */
  gain: number | null;
}

const groupByMonth = (rows: SipRow[], nav: number | null): Map<string, MonthEntry> => {
  const months = new Map<string, MonthEntry>();
  for (const r of rows) {
    const at = monthOf(r.date);
    if (!at) continue;
    const key = `${at.year}-${at.month}`;
    const m = months.get(key) ?? { key, ...at, count: 0, paid: 0, units: 0, navCost: 0, dividendUnits: 0, soldUnits: 0, soldAmount: 0, gain: null };
    if (r.kind === "instalment") {
      m.count++;
      m.paid += r.amount;
      m.units += r.units;
      m.navCost = m.navCost !== null && r.navPaid ? m.navCost + r.units * r.navPaid : null;
    } else if (r.kind === "dividend_units") {
      m.dividendUnits += r.units;
    } else {
      m.soldUnits += r.units;
      m.soldAmount += r.amount;
    }
    months.set(key, m);
  }
  if (nav) for (const m of months.values()) if (m.count > 0) m.gain = m.units * nav - m.paid;
  return months;
};

/** Differences under a rupee are the statement's rounding, not a gain or a loss. */
const directionOf = (gain: number | null): "up" | "down" | "flat" =>
  gain === null || Math.abs(gain) < 1 ? "flat" : gain > 0 ? "up" : "down";

const LOOK = {
  up: { icon: ArrowUp, cell: "border-success/30 bg-success/10 text-success", text: "text-success" },
  down: { icon: ArrowDown, cell: "border-destructive/25 bg-destructive/5 text-destructive", text: "text-destructive" },
  flat: { icon: Minus, cell: "border-border bg-muted text-muted-foreground", text: "text-muted-foreground" },
};

/**
 * The SIP as a passbook: one row per year, one box per month, a mark in every month with an
 * instalment. The arrow says whether that month's units are worth more or less than was paid.
 */
export const SipPassbook = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  const [picked, setPicked] = useState<string | null>(null);

  const months = groupByMonth(fund.rows, fund.nav);
  const entries = [...months.values()];
  const now = monthOf(new Date());
  const first = entries[0];
  if (!first || !now) return null;

  const lastPaid = [...entries].reverse().find((m) => m.count > 0) ?? entries[entries.length - 1];
  // A picked month from the other date system no longer exists after switching: fall back to the latest.
  const selected = (picked && months.get(picked)) || lastPaid;
  const years = Array.from({ length: now.year - first.year + 1 }, (_, i) => first.year + i);
  const indexOf = (y: number, m: number) => y * 12 + m;
  const look = LOOK[directionOf(selected.gain)];

  const countText = (n: number) => t(n === 1 ? "sip.monthOne" : "sip.monthMany", { count: n });
  const labelOf = (m: MonthEntry) =>
    [
      `${monthName(m.month)} ${m.year}`,
      m.count > 0 && `${countText(m.count)}, ${t("sip.monthPaid", { amount: fmtMoney(m.paid) })}`,
      m.gain !== null && t(directionOf(m.gain) === "down" ? "sip.legendDown" : "sip.legendUp"),
      m.dividendUnits > 0 && t("sip.monthDividend", { units: units2(m.dividendUnits) }),
      m.soldUnits > 0 && t("sip.monthSold", { units: units2(m.soldUnits), amount: fmtMoney(m.soldAmount) }),
    ]
      .filter(Boolean)
      .join(". ");

  return (
    <div className="surface p-4 sm:p-5">
      <div className="grid grid-cols-[2.25rem_repeat(12,minmax(0,1fr))] items-center gap-1 sm:gap-1.5">
        <span />
        {MONTHS.map((i) => (
          <span key={i} className="text-center text-[11px] leading-tight text-muted-foreground" aria-hidden="true">
            <span className="sm:hidden">{i + 1}</span>
            <span className="hidden sm:inline">{monthName(i)}</span>
          </span>
        ))}

        {years.map((year) => [
          <span key={year} className="font-mono text-xs text-muted-foreground">
            {year}
          </span>,
          ...MONTHS.map((month) => {
            const key = `${year}-${month}`;
            const m = months.get(key);
            const at = indexOf(year, month);
            if (!m) {
              const inRange = at >= indexOf(first.year, first.month) && at <= indexOf(now.year, now.month);
              return (
                <span
                  key={key}
                  aria-hidden="true"
                  className={cn("h-11 rounded-md", inRange && "border border-dashed border-border")}
                />
              );
            }
            const dir = directionOf(m.gain);
            const Icon = m.count > 0 ? LOOK[dir].icon : m.dividendUnits > 0 ? Gift : Undo2;
            return (
              <button
                key={key}
                type="button"
                aria-label={labelOf(m)}
                aria-pressed={selected.key === key}
                onClick={() => setPicked(key)}
                className={cn(
                  "relative flex h-11 min-w-0 flex-col items-center justify-center rounded-md border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  m.count > 0 ? LOOK[dir].cell : "border-primary/30 bg-primary/10 text-primary",
                  selected.key === key && "ring-2 ring-primary",
                )}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                {m.count > 1 && <span className="font-mono text-[11px] font-semibold leading-none">{m.count}</span>}
                {m.count > 0 && m.dividendUnits > 0 && (
                  <span className="absolute right-0.5 top-0.5 h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
                )}
              </button>
            );
          }),
        ])}
      </div>

      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <li className="flex items-center gap-1">
          <ArrowUp className="h-3.5 w-3.5 text-success" aria-hidden="true" />
          {t("sip.legendUp")}
        </li>
        <li className="flex items-center gap-1">
          <ArrowDown className="h-3.5 w-3.5 text-destructive" aria-hidden="true" />
          {t("sip.legendDown")}
        </li>
        {fund.dividendUnits > 0 && (
          <li className="flex items-center gap-1">
            <span className="mx-1 h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
            {t("sip.legendDividend")}
          </li>
        )}
      </ul>

      <div className="mt-4 flex items-start justify-between gap-3 border-t border-border pt-3 text-sm" aria-live="polite">
        <div className="min-w-0">
          <p className="font-semibold">
            {monthName(selected.month)} {selected.year}
          </p>
          {selected.count > 0 && (
            <p className="text-muted-foreground">
              {countText(selected.count)}
              {selected.navCost !== null && ` · ${t("sip.monthNav", { nav: `${currencyPrefix()} ${(selected.navCost / selected.units).toFixed(2)}` })}`}
            </p>
          )}
          {selected.dividendUnits > 0 && (
            <p className="text-muted-foreground">{t("sip.monthDividend", { units: units2(selected.dividendUnits) })}</p>
          )}
          {selected.soldUnits > 0 && (
            <p className="text-muted-foreground">
              {t("sip.monthSold", { units: units2(selected.soldUnits), amount: fmtMoney(selected.soldAmount) })}
            </p>
          )}
        </div>
        {selected.count > 0 && (
          <div className="shrink-0 text-right">
            <p>{t("sip.monthPaid", { amount: fmtMoney(selected.paid) })}</p>
            {selected.gain !== null && (
              <p className={cn("font-semibold", look.text)}>
                {t("sip.monthWorth", { amount: fmtMoney(selected.paid + selected.gain) })}
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
