import { useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ChartCard, CHART, SECTOR_PALETTE, TooltipBox } from '@/components/charts';
import { useT } from '@/i18n';
import { fmtMoney, fmtMoneyCompact, fmtPercent } from '@/i18n/format';
import { cn } from '@/lib/utils';
import type { QuarterRecord } from '@/types/quarterly';
import { COMPARE_SERIES_COLORS, type ComparedStock } from './CompareControls';

type TrendMetricKey =
  | 'revenue_ttm'
  | 'net_profit_ttm'
  | 'eps_ttm'
  | 'roe_ttm'
  | 'net_margin'
  | 'debt_to_equity'
  | 'current_ratio';

interface TrendMetricOption {
  key: TrendMetricKey;
  labelKey: string;
  unit: 'Cr' | 'Rs' | '%' | 'x';
  extract: (q: QuarterRecord) => number | null;
}

const readComp = (q: QuarterRecord, key: string): number | null => {
  const map = q.computed as unknown as Record<string, number | null | undefined> | undefined;
  const v = map?.[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
};

const readRaw = (q: QuarterRecord, keys: string[]): number | null => {
  if (!q.raw) return null;
  for (const k of keys) {
    const val = q.raw[k];
    if (typeof val === 'number' && Number.isFinite(val)) return val;
    const target = k.toLowerCase().replace(/\s+/g, '');
    const found = Object.keys(q.raw).find((rk) => rk.toLowerCase().replace(/\s+/g, '') === target);
    if (found) {
      const fv = q.raw[found];
      if (typeof fv === 'number' && Number.isFinite(fv)) return fv;
    }
  }
  return null;
};

const toCr = (v: number | null): number | null => (v !== null ? +(v / 10_000_000).toFixed(2) : null);

const TREND_METRICS: TrendMetricOption[] = [
  { key: 'revenue_ttm', labelKey: 'compare.tm_revTtm', unit: 'Cr', extract: (q) => toCr(readComp(q, 'revenue_ttm')) },
  { key: 'net_profit_ttm', labelKey: 'compare.tm_npTtm', unit: 'Cr', extract: (q) => toCr(readComp(q, 'net_profit_ttm')) },
  { key: 'eps_ttm', labelKey: 'compare.tm_epsTtm', unit: 'Rs', extract: (q) => readComp(q, 'eps_ttm') },
  { key: 'roe_ttm', labelKey: 'compare.tm_roe', unit: '%', extract: (q) => readComp(q, 'roe_ttm') },
  { key: 'net_margin', labelKey: 'compare.tm_netMargin', unit: '%', extract: (q) => readComp(q, 'net_margin') },
  { key: 'debt_to_equity', labelKey: 'compare.tm_de', unit: 'x', extract: (q) => readComp(q, 'debt_to_equity') },
  {
    key: 'current_ratio',
    labelKey: 'compare.tm_currentRatio',
    unit: 'x',
    extract: (q) => {
      const c = readComp(q, 'current_ratio');
      if (c !== null) return c;
      const ca = readRaw(q, ['Current Assets', 'current_assets']);
      const cl = readRaw(q, ['Current Liabilities', 'current_liabilities']);
      return ca !== null && cl !== null && cl > 0 ? +(ca / cl).toFixed(2) : null;
    },
  },
];

const parseFyStart = (fy: string): number => {
  const n = parseInt(fy.split(/[-/]/)[0], 10);
  return Number.isFinite(n) ? n : 0;
};

const formatTrendValue = (unit: TrendMetricOption['unit'], v: number): string => {
  if (unit === 'Cr') return fmtMoneyCompact(v * 10_000_000);
  if (unit === 'Rs') return fmtMoney(v, true);
  if (unit === '%') return fmtPercent(v, 2, false);
  return `${v.toFixed(2)}x`;
};

const formatYAxisTick = (v: number): string =>
  Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(Math.abs(v) >= 10000 ? 0 : 1)}k` : String(v);

interface CompareTrendChartsProps {
  stocks: ComparedStock[];
}

export const CompareTrendCharts = ({ stocks }: CompareTrendChartsProps) => {
  const { t } = useT();
  const [selectedMetric, setSelectedMetric] = useState<TrendMetricKey>('net_profit_ttm');
  const [chartType, setChartType] = useState<'line' | 'bar'>('line');
  const [windowSize, setWindowSize] = useState<string>('12');
  const [capMode, setCapMode] = useState<'abs' | 'pct'>('abs');

  const metricDef = TREND_METRICS.find((m) => m.key === selectedMetric) ?? TREND_METRICS[0];

  // Align quarters chronologically across all compared stocks
  const alignedTrendData = useMemo(() => {
    const slotMap = new Map<
      string,
      { sortKey: number; label: string; values: Record<string, number | null> }
    >();

    for (const s of stocks) {
      const quarters = s.quarterly?.quarters ?? [];
      for (const q of quarters) {
        const fyYear = parseFyStart(q.fy);
        const key = `${fyYear}-${q.quarter}`;
        let slot = slotMap.get(key);
        if (!slot) {
          const shortFy = q.fy.length >= 7 ? `${q.fy.slice(2, 4)}-${q.fy.slice(5, 7)}` : q.fy;
          slot = {
            sortKey: fyYear * 10 + q.quarter,
            label: q.quarter_label || `Q${q.quarter} ${shortFy}`,
            values: {},
          };
          slotMap.set(key, slot);
        }
        slot.values[s.symbol] = metricDef.extract(q);
      }
    }

    const sorted = Array.from(slotMap.values()).sort((a, b) => a.sortKey - b.sortKey);
    const sliced = windowSize === 'all' ? sorted : sorted.slice(-Number(windowSize));

    return sliced.map((slot) => {
      const point: Record<string, string | number | null> = { label: slot.label };
      for (const s of stocks) {
        point[s.symbol] = slot.values[s.symbol] ?? null;
      }
      return point;
    });
  }, [stocks, metricDef, windowSize]);

  const hasTrendData = useMemo(
    () =>
      alignedTrendData.some((pt) =>
        stocks.some((s) => pt[s.symbol] !== null && pt[s.symbol] !== undefined),
      ),
    [alignedTrendData, stocks],
  );

  // Latest-quarter Capital Structure comparison (Paid-Up Capital vs Reserves vs Borrowings)
  const capStructureData = useMemo(() => {
    return stocks
      .map((s) => {
        const qs = s.quarterly?.quarters ?? [];
        const latestQ = qs[qs.length - 1];
        if (!latestQ) return null;

        const paidUp =
          readRaw(latestQ, ['Paid Up Capital', 'paid_up_capital']) ??
          s.meta?.paidUpCapital ??
          0;
        const explicitReserves = readRaw(latestQ, [
          'Reserve and Surplus',
          'Reserves and Surplus',
          'Reserves',
          'reserves',
        ]);
        const totalEquity = readRaw(latestQ, ['Total Equity', 'total_equity']);
        const reserves =
          explicitReserves !== null
            ? Math.max(0, explicitReserves)
            : totalEquity !== null
              ? Math.max(0, totalEquity - paidUp)
              : 0;
        const borrowings = Math.max(
          0,
          readRaw(latestQ, ['Borrowings', 'lt_loan', 'borrowings']) ?? 0,
        );
        const total = paidUp + reserves + borrowings;
        if (total <= 0) return null;

        const paidUpCr = +(paidUp / 10_000_000).toFixed(2);
        const reservesCr = +(reserves / 10_000_000).toFixed(2);
        const borrowingsCr = +(borrowings / 10_000_000).toFixed(2);

        return {
          symbol: s.symbol,
          quarterLabel: latestQ.quarter_label,
          paidUpRaw: paidUp,
          reservesRaw: reserves,
          borrowingsRaw: borrowings,
          totalRaw: total,
          paidUp: capMode === 'pct' ? +((paidUp / total) * 100).toFixed(1) : paidUpCr,
          reserves: capMode === 'pct' ? +((reserves / total) * 100).toFixed(1) : reservesCr,
          borrowings: capMode === 'pct' ? +((borrowings / total) * 100).toFixed(1) : borrowingsCr,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [stocks, capMode]);

  const anyLoading = stocks.some((s) => s.loading);

  return (
    <div className="space-y-6">
      {/* Multi-Quarter Trend Overlay Chart */}
      <ChartCard
        title={t('compare.trendTitle')}
        subtitle={t('compare.trendSubtitle')}
        loading={anyLoading && !hasTrendData}
        empty={!hasTrendData}
        emptyMessage={t('compare.trendEmpty')}
        height={320}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select value={windowSize} onValueChange={setWindowSize}>
              <SelectTrigger className="h-9 w-[135px] text-xs" aria-label={t('compare.quartersWindow')}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="8">{t('compare.lastNQ', { n: 8 })}</SelectItem>
                <SelectItem value="12">{t('compare.lastNQ', { n: 12 })}</SelectItem>
                <SelectItem value="16">{t('compare.lastNQ', { n: 16 })}</SelectItem>
                <SelectItem value="all">{t('compare.allQ')}</SelectItem>
              </SelectContent>
            </Select>

            <div className="flex rounded-md border border-border" role="group">
              <Button
                type="button"
                variant={chartType === 'line' ? 'secondary' : 'ghost'}
                size="sm"
                className="h-9 rounded-r-none px-3 text-xs"
                onClick={() => setChartType('line')}
              >
                {t('compare.chartLine')}
              </Button>
              <Button
                type="button"
                variant={chartType === 'bar' ? 'secondary' : 'ghost'}
                size="sm"
                className="h-9 rounded-l-none px-3 text-xs"
                onClick={() => setChartType('bar')}
              >
                {t('compare.chartBar')}
              </Button>
            </div>
          </div>
        }
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-3">
              {stocks.map((s, idx) => (
                <span key={s.symbol} className="inline-flex items-center gap-1.5 font-mono text-xs text-foreground">
                  <span
                    aria-hidden="true"
                    className="h-2.5 w-2.5 rounded-sm"
                    style={{ background: COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length] }}
                  />
                  {s.symbol}
                </span>
              ))}
            </div>
            <span>
              {t('quarterly.quartersShown', { n: alignedTrendData.length })}
            </span>
          </div>
        }
      >
        <div className="space-y-4">
          {/* Metric Switcher Pills */}
          <div className="flex flex-wrap items-center gap-1.5">
            {TREND_METRICS.map((m) => {
              const active = m.key === selectedMetric;
              return (
                <button
                  key={m.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedMetric(m.key)}
                  className={cn(
                    'rounded-full border px-3 py-1 text-xs font-medium transition-colors',
                    active
                      ? 'border-primary bg-primary text-primary-foreground'
                      : 'border-border bg-background text-muted-foreground hover:border-primary/40 hover:text-foreground',
                  )}
                >
                  {t(m.labelKey)}
                </button>
              );
            })}
          </div>

          <div className="h-[300px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={alignedTrendData}
                margin={{ top: 8, right: 12, left: 0, bottom: 4 }}
                barCategoryGap="22%"
                barGap={2}
              >
                <CartesianGrid vertical={false} stroke={CHART.grid} />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 11, fill: CHART.axis }}
                  tickLine={false}
                  axisLine={false}
                  interval="preserveStartEnd"
                  minTickGap={12}
                />
                <YAxis
                  width={56}
                  tick={{ fontSize: 11, fill: CHART.axis }}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={formatYAxisTick}
                  unit={metricDef.unit === '%' ? '%' : metricDef.unit === 'x' ? 'x' : undefined}
                />
                <ReferenceLine y={0} stroke={CHART.axis} strokeOpacity={0.5} />
                <Tooltip
                  cursor={{ fill: CHART.cursor, opacity: 0.5 }}
                  content={({ active, payload, label }) => {
                    if (!active || !payload?.length) return null;
                    return (
                      <TooltipBox
                        title={`${label} — ${t(metricDef.labelKey)}`}
                        rows={payload.map((entry) => ({
                          label: String(entry.name || entry.dataKey),
                          color: entry.color,
                          value:
                            entry.value !== null && entry.value !== undefined
                              ? formatTrendValue(metricDef.unit, Number(entry.value))
                              : '-',
                        }))}
                      />
                    );
                  }}
                />
                {stocks.map((s, idx) => {
                  const color = COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length];
                  return chartType === 'bar' ? (
                    <Bar
                      key={s.symbol}
                      dataKey={s.symbol}
                      name={s.symbol}
                      fill={color}
                      maxBarSize={24}
                      isAnimationActive={false}
                    />
                  ) : (
                    <Line
                      key={s.symbol}
                      type="linear"
                      dataKey={s.symbol}
                      name={s.symbol}
                      stroke={color}
                      strokeWidth={2.25}
                      dot={{ r: 3, strokeWidth: 0, fill: color }}
                      activeDot={{ r: 5 }}
                      connectNulls
                      isAnimationActive={false}
                    />
                  );
                })}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </div>
      </ChartCard>

      {/* Capital Structure Comparison Bar Chart */}
      <ChartCard
        title={t('compare.capStructTitle')}
        subtitle={t('compare.capStructSubtitle')}
        loading={anyLoading && capStructureData.length === 0}
        empty={capStructureData.length === 0}
        emptyMessage={t('compare.capStructEmpty')}
        height={280}
        actions={
          <div className="flex rounded-md border border-border" role="group">
            <Button
              type="button"
              variant={capMode === 'abs' ? 'secondary' : 'ghost'}
              size="sm"
              className="h-9 rounded-r-none px-3 text-xs"
              onClick={() => setCapMode('abs')}
            >
              {t('compare.capModeAbs')}
            </Button>
            <Button
              type="button"
              variant={capMode === 'pct' ? 'secondary' : 'ghost'}
              size="sm"
              className="h-9 rounded-l-none px-3 text-xs"
              onClick={() => setCapMode('pct')}
            >
              {t('compare.capModePct')}
            </Button>
          </div>
        }
        footer={
          <div className="flex flex-wrap items-center gap-4">
            <span className="inline-flex items-center gap-1.5 text-xs">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm" style={{ background: SECTOR_PALETTE[0] }} />
              {t('compare.capPaidUp')}
            </span>
            <span className="inline-flex items-center gap-1.5 text-xs">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm" style={{ background: SECTOR_PALETTE[2] }} />
              {t('compare.capReserves')}
            </span>
            <span className="inline-flex items-center gap-1.5 text-xs">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm" style={{ background: SECTOR_PALETTE[1] }} />
              {t('compare.capBorrowings')}
            </span>
          </div>
        }
      >
        <div className="h-[260px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={capStructureData}
              margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
              barCategoryGap="28%"
            >
              <CartesianGrid vertical={false} stroke={CHART.grid} />
              <XAxis
                dataKey="symbol"
                tick={{ fontSize: 12, fill: CHART.axis }}
                tickLine={false}
                axisLine={false}
              />
              <YAxis
                width={56}
                tick={{ fontSize: 11, fill: CHART.axis }}
                tickLine={false}
                axisLine={false}
                domain={capMode === 'pct' ? [0, 100] : ['auto', 'auto']}
                tickFormatter={formatYAxisTick}
                unit={capMode === 'pct' ? '%' : undefined}
              />
              <Tooltip
                cursor={{ fill: CHART.cursor, opacity: 0.5 }}
                content={({ active, payload }) => {
                  const row = payload?.[0]?.payload as (typeof capStructureData)[number] | undefined;
                  if (!active || !row) return null;
                  const pctOf = (part: number) =>
                    row.totalRaw > 0 ? `${((part / row.totalRaw) * 100).toFixed(1)}%` : '-';
                  return (
                    <TooltipBox
                      title={`${row.symbol} (${row.quarterLabel})`}
                      rows={[
                        {
                          label: t('compare.capPaidUp'),
                          color: SECTOR_PALETTE[0],
                          value: `${fmtMoneyCompact(row.paidUpRaw)} (${pctOf(row.paidUpRaw)})`,
                        },
                        {
                          label: t('compare.capReserves'),
                          color: SECTOR_PALETTE[2],
                          value: `${fmtMoneyCompact(row.reservesRaw)} (${pctOf(row.reservesRaw)})`,
                        },
                        {
                          label: t('compare.capBorrowings'),
                          color: SECTOR_PALETTE[1],
                          value: `${fmtMoneyCompact(row.borrowingsRaw)} (${pctOf(row.borrowingsRaw)})`,
                        },
                        {
                          label: t('compare.capTotalFunding'),
                          value: fmtMoneyCompact(row.totalRaw),
                        },
                      ]}
                    />
                  );
                }}
              />
              <Bar
                dataKey="paidUp"
                name={t('compare.capPaidUp')}
                stackId="cap"
                fill={SECTOR_PALETTE[0]}
                maxBarSize={56}
                isAnimationActive={false}
              />
              <Bar
                dataKey="reserves"
                name={t('compare.capReserves')}
                stackId="cap"
                fill={SECTOR_PALETTE[2]}
                maxBarSize={56}
                isAnimationActive={false}
              />
              <Bar
                dataKey="borrowings"
                name={t('compare.capBorrowings')}
                stackId="cap"
                fill={SECTOR_PALETTE[1]}
                maxBarSize={56}
                isAnimationActive={false}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>
    </div>
  );
};
