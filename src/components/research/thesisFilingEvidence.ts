import type { QuarterRecord } from "@/types/quarterly";

export type FilingMetric = "netProfit" | "eps" | "revenue";

const measures = {
  netProfit: { label: "Net profit", raw: ["Net Profit"], computed: "net_profit_till_qtr" },
  eps: { label: "Reported EPS", raw: ["EPS Reported", "EPS(Rs.)"], computed: "eps_reported" },
  revenue: { label: "Revenue / operating income", raw: ["Revenue", "Total Operating Income"], computed: "revenue_till_qtr" },
} as const;

function fiscalYear(fy: string) {
  const match = /^(?:FY\s*)?(\d{2,4})\s*[-/]/i.exec(fy?.trim() ?? "");
  if (!match) return NaN;
  const year = Number(match[1]);
  return year < 1000 ? 2000 + year : year;
}

export function filingPeriodOrder(fy: string, quarter: number) {
  const year = fiscalYear(fy);
  return Number.isFinite(year) && [1, 2, 3, 4].includes(quarter)
    ? year * 4 + quarter
    : Number.NEGATIVE_INFINITY;
}

export function selectFilingPair(records: QuarterRecord[], metricKey: FilingMetric = "netProfit") {
  let current: QuarterRecord | null = null;
  let latestOrder = -Infinity;
  for (const record of records) {
    const order = filingPeriodOrder(record.fy, record.quarter);
    if (order > latestOrder) {
      latestOrder = order;
      current = record;
    }
  }
  if (!current) return null;
  const prior = records.find((record) => filingPeriodOrder(record.fy, record.quarter) === latestOrder - 4) ?? null;
  const measure = measures[metricKey] ?? measures.netProfit;
  const candidates = measure.raw.map((field) => ({
    current: current.raw?.[field], prior: prior?.raw?.[field],
  }));
  candidates.push({ current: current.computed?.[measure.computed], prior: prior?.computed?.[measure.computed] });
  // Both figures must come from the same field and calculation basis.
  const matched = candidates.find((pair) => Number.isFinite(pair.current) && Number.isFinite(pair.prior));
  const available = matched ?? candidates.find((pair) => Number.isFinite(pair.current));
  return { current, prior, metric: measure.label, currentValue: available?.current ?? null, priorValue: matched?.prior ?? null };
}
