// src/components/PriceHistoryChart.tsx
// Daily price history & position chart using Recharts (Area + subtle Volume strip).
// Displays 52-week range position, % vs all-time high, 3Y price percentile, and Avg Cost reference.

import { useState, useMemo, useId, useEffect, useCallback } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import {
  ComposedChart,
  Area,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from 'recharts';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { CHART, axisTick, axisLine, gridProps, fmtAxisCompact } from '@/components/charts';
import {
  getPriceHistory,
  loadStoredPriceRange,
  saveStoredPriceRange,
  type PriceBar,
  type PriceRange,
  type PriceSeriesType,
} from '@/services/priceHistoryApi';
import { useT } from '@/i18n';
import { fmtDate, fmtDayMonth, fmtMoney, fmtMonthYear, fmtNumber, fmtPercent } from '@/i18n/format';
import { cn } from '@/lib/utils';

interface PriceHistoryChartProps {
  symbol: string;
  ltp?: number | null;
  avgCost?: number | null;
  range?: PriceRange;
  onRangeChange?: (range: PriceRange) => void;
}

const RANGES: { value: PriceRange; label: string; shortcut?: string }[] = [
  { value: '3m', label: '3M' },
  { value: '6m', label: '6M', shortcut: '6' },
  { value: '1y', label: '1Y', shortcut: '1' },
  { value: '3y', label: '3Y', shortcut: '3' },
  { value: '5y', label: '5Y', shortcut: '5' },
  { value: 'all', label: 'ALL', shortcut: 'A' },
];

const SERIES_STORAGE_KEY = 'pi.priceHistory.series';
const VOLUME_STORAGE_KEY = 'pi.priceHistory.volume';
const WEEKLY_BUCKET_THRESHOLD = 450;

function loadStoredSeries(): PriceSeriesType {
  try {
    return localStorage.getItem(SERIES_STORAGE_KEY) === 'raw' ? 'raw' : 'adjusted';
  } catch {
    return 'adjusted';
  }
}

function loadStoredVolume(): boolean {
  try {
    return localStorage.getItem(VOLUME_STORAGE_KEY) !== '0';
  } catch {
    return true;
  }
}

function subtractDaysIso(latestIso: string, days: number): string {
  const [y, m, d] = latestIso.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d - days)).toISOString().slice(0, 10);
}

function subtractYearsIso(latestIso: string, years: number): string {
  const [y, m, d] = latestIso.split('-').map(Number);
  const targetYear = y - years;
  const maxDay = new Date(Date.UTC(targetYear, m, 0)).getUTCDate();
  return `${String(targetYear).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(Math.min(d, maxDay)).padStart(2, '0')}`;
}

function slicePricesByRange(prices: PriceBar[], range: PriceRange): PriceBar[] {
  if (range === 'all' || prices.length === 0) return prices;
  const latestIso = prices[prices.length - 1].date;
  let cutoff: string;
  switch (range) {
    case '3m':
      cutoff = subtractDaysIso(latestIso, 91);
      break;
    case '6m':
      cutoff = subtractDaysIso(latestIso, 183);
      break;
    case '1y':
      cutoff = subtractYearsIso(latestIso, 1);
      break;
    case '3y':
      cutoff = subtractYearsIso(latestIso, 3);
      break;
    case '5y':
      cutoff = subtractYearsIso(latestIso, 5);
      break;
  }
  return prices.filter((p) => p.date >= cutoff);
}

function weekStartKey(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const diff = (dt.getUTCDay() + 6) % 7;
  dt.setUTCDate(dt.getUTCDate() - diff);
  return dt.toISOString().slice(0, 10);
}

function bucketPricesWeekly(prices: PriceBar[]): PriceBar[] {
  const buckets: PriceBar[] = [];
  let currentKey = '';
  for (const bar of prices) {
    const key = weekStartKey(bar.date);
    if (key !== currentKey) {
      currentKey = key;
      buckets.push({ ...bar });
    } else {
      const prev = buckets[buckets.length - 1];
      prev.date = bar.date;
      prev.close = bar.close;
      if (bar.high != null) prev.high = prev.high != null ? Math.max(prev.high, bar.high) : bar.high;
      if (bar.low != null) prev.low = prev.low != null ? Math.min(prev.low, bar.low) : bar.low;
      if (bar.volume != null) prev.volume = (prev.volume ?? 0) + bar.volume;
    }
  }
  return buckets;
}

const isTypingTarget = (t: EventTarget | null): boolean => {
  const el = t as HTMLElement | null;
  if (!el || !el.tagName) return false;
  const tag = el.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  return el.isContentEditable || el.getAttribute('role') === 'textbox' || el.getAttribute('role') === 'combobox';
};

const overlayOpen = (): boolean =>
  !!document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]');

interface ChartRow extends PriceBar {
  pctFromAthBar: number;
}

const PriceTooltip = ({
  active,
  payload,
  allTimeHigh,
  t,
}: {
  active?: boolean;
  payload?: any[];
  allTimeHigh: number;
  t: (key: string, vars?: Record<string, string | number>) => string;
}) => {
  if (!active || !payload?.length) return null;
  const bar = payload[0]?.payload as ChartRow | undefined;
  if (!bar) return null;

  const hasRange = bar.high != null && bar.low != null;
  const athDiff = allTimeHigh > 0 ? ((bar.close - allTimeHigh) / allTimeHigh) * 100 : 0;

  return (
    <div className="rounded-lg border border-border bg-card px-3 py-2.5 text-xs shadow-sm">
      <p className="mb-1.5 font-semibold text-foreground">{fmtDate(bar.date)}</p>
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-6">
          <span className="text-muted-foreground">{t('quarterly.priceClose')}</span>
          <span className="font-mono font-semibold text-foreground">{fmtMoney(bar.close, true)}</span>
        </div>
        {hasRange && (
          <div className="flex items-center justify-between gap-6">
            <span className="text-muted-foreground">{t('quarterly.priceHighLow')}</span>
            <span className="font-mono text-foreground">
              {fmtMoney(bar.high, true)} / {fmtMoney(bar.low, true)}
            </span>
          </div>
        )}
        {bar.volume != null && (
          <div className="flex items-center justify-between gap-6">
            <span className="text-muted-foreground">{t('quarterly.priceVolume')}</span>
            <span className="font-mono text-foreground">{fmtNumber(bar.volume)}</span>
          </div>
        )}
        <div className="flex items-center justify-between gap-6 border-t border-border/60 pt-1">
          <span className="text-muted-foreground">{t('quarterly.priceBelowAth')}</span>
          <span className={cn('font-mono font-medium', athDiff >= -0.05 ? 'text-success' : 'text-muted-foreground')}>
            {athDiff >= -0.05 ? t('quarterly.priceAtAth') : fmtPercent(athDiff, 1)}
          </span>
        </div>
      </div>
    </div>
  );
};

export const PriceHistoryChart = ({
  symbol,
  ltp,
  avgCost,
  range: controlledRange,
  onRangeChange,
}: PriceHistoryChartProps) => {
  const { t } = useT();
  const gradientId = useId().replace(/:/g, '');
  const [uncontrolledRange, setUncontrolledRange] = useState<PriceRange>(loadStoredPriceRange);
  const range = controlledRange ?? uncontrolledRange;
  const setRange = useCallback(
    (next: PriceRange) => {
      saveStoredPriceRange(next);
      if (onRangeChange) {
        onRangeChange(next);
      } else {
        setUncontrolledRange(next);
      }
    },
    [onRangeChange]
  );

  const [series, setSeriesState] = useState<PriceSeriesType>(loadStoredSeries);
  const setSeries = useCallback((next: PriceSeriesType) => {
    setSeriesState(next);
    try {
      localStorage.setItem(SERIES_STORAGE_KEY, next);
    } catch {
      // Ignore storage errors
    }
  }, []);

  const [showVolume, setShowVolume] = useState<boolean>(loadStoredVolume);
  const toggleVolume = useCallback(() => {
    setShowVolume((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(VOLUME_STORAGE_KEY, next ? '1' : '0');
      } catch {
        // Ignore storage errors
      }
      return next;
    });
  }, []);

  // Keyboard shortcuts while the price chart is active (skipped when typing or overlay open)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.isComposing) return;
      if (isTypingTarget(e.target) || overlayOpen()) return;
      const k = e.key.toLowerCase();
      if (k === '6') {
        e.preventDefault();
        setRange('6m');
      } else if (k === '1') {
        e.preventDefault();
        setRange('1y');
      } else if (k === '3') {
        e.preventDefault();
        setRange('3y');
      } else if (k === '5') {
        e.preventDefault();
        setRange('5y');
      } else if (k === 'a') {
        e.preventDefault();
        setRange('all');
      } else if (k === '[') {
        e.preventDefault();
        const idx = RANGES.findIndex((r) => r.value === range);
        if (idx > 0) setRange(RANGES[idx - 1].value);
      } else if (k === ']') {
        e.preventDefault();
        const idx = RANGES.findIndex((r) => r.value === range);
        if (idx >= 0 && idx < RANGES.length - 1) setRange(RANGES[idx + 1].value);
      } else if (k === 'v') {
        e.preventDefault();
        toggleVolume();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [range, setRange, toggleVolume]);

  // Fetch full history once per (symbol, series) so range switching is instant client-side
  const { data, isLoading, isFetching, isError, error } = useQuery({
    queryKey: ['price-history', symbol, series],
    queryFn: () => getPriceHistory(symbol, { series, range: 'all' }),
    enabled: Boolean(symbol),
    staleTime: 5 * 60 * 1000,
    placeholderData: keepPreviousData,
    retry: 1,
    refetchOnWindowFocus: false,
  });

  const stats = data?.stats;
  const effectivePrice = useMemo(() => {
    if (ltp != null && ltp > 0) return ltp;
    return stats?.latestClose ?? null;
  }, [ltp, stats]);

  const position52w = useMemo(() => {
    if (!stats) return null;
    const low = effectivePrice != null ? Math.min(stats.low52w, effectivePrice) : stats.low52w;
    const high = effectivePrice != null ? Math.max(stats.high52w, effectivePrice) : stats.high52w;
    const pct =
      effectivePrice != null && high > low
        ? Math.max(0, Math.min(100, ((effectivePrice - low) / (high - low)) * 100))
        : stats.pctIn52wRange;
    const pill =
      pct >= 75
        ? { label: t('quarterly.pricePosNearHigh'), cls: 'border-success/40 bg-success/10 text-success' }
        : pct <= 25
          ? { label: t('quarterly.pricePosNearLow'), cls: 'border-destructive/40 bg-destructive/10 text-destructive' }
          : { label: t('quarterly.pricePosMid'), cls: 'border-warning/40 bg-warning/10 text-warning' };
    return { low, high, pct, pill };
  }, [stats, effectivePrice, t]);

  const effectivePctFromAth = useMemo(() => {
    if (!stats || effectivePrice == null || stats.allTimeHigh <= 0) return stats?.pctFromAth ?? null;
    const ath = Math.max(stats.allTimeHigh, effectivePrice);
    return ((effectivePrice - ath) / ath) * 100;
  }, [stats, effectivePrice]);

  const slicedPrices = useMemo(() => {
    if (!data?.prices?.length) return [];
    return slicePricesByRange(data.prices, range);
  }, [data, range]);

  const isWeeklyBucketed = slicedPrices.length > WEEKLY_BUCKET_THRESHOLD;

  const chartData: ChartRow[] = useMemo(() => {
    if (!slicedPrices.length) return [];
    const displayBars = isWeeklyBucketed ? bucketPricesWeekly(slicedPrices) : slicedPrices;
    const ath = stats?.allTimeHigh ?? 0;
    return displayBars.map((p) => ({
      ...p,
      pctFromAthBar: ath > 0 ? ((p.close - ath) / ath) * 100 : 0,
    }));
  }, [slicedPrices, isWeeklyBucketed, stats]);

  const { periodHigh, periodLow, yDomain, show52wLines } = useMemo(() => {
    if (!slicedPrices.length || !stats) {
      return {
        periodHigh: null as number | null,
        periodLow: null as number | null,
        yDomain: ['auto', 'auto'] as [number | 'auto', number | 'auto'],
        show52wLines: false,
      };
    }
    let pHigh = -Infinity;
    let pLow = Infinity;
    for (const d of slicedPrices) {
      if (d.close > pHigh) pHigh = d.close;
      if (d.close < pLow) pLow = d.close;
    }

    const use52w = range === '1y' || range === '3y' || range === '5y' || range === 'all';
    const values = [pLow, pHigh];
    if (use52w) {
      values.push(stats.low52w, stats.high52w);
    }
    if (avgCost != null && avgCost > 0) {
      values.push(avgCost);
    }

    const minV = Math.min(...values);
    const maxV = Math.max(...values);
    const span = Math.max(maxV - minV, maxV * 0.04, 1);
    const lower = Math.max(0, minV - span * 0.16);
    const upper = maxV + span * 0.13;

    return {
      periodHigh: pHigh,
      periodLow: pLow,
      yDomain: [Math.floor(lower), Math.ceil(upper)] as [number, number],
      show52wLines: use52w,
    };
  }, [slicedPrices, stats, range, avgCost]);

  const lineColor = useMemo(() => {
    if (chartData.length < 2) return CHART.accent;
    const first = chartData[0].close;
    const last = chartData[chartData.length - 1].close;
    return last >= first ? CHART.accent : CHART.loss;
  }, [chartData]);

  const formatXTick = (iso: string) =>
    range === '3m' || range === '6m' ? fmtDayMonth(iso) : fmtMonthYear(iso);

  const hasVolume = useMemo(() => chartData.some((d) => (d.volume ?? 0) > 0), [chartData]);

  if (!symbol) return null;

  return (
    <div className="space-y-4 rounded-xl border border-border bg-muted/15 p-3 sm:p-4">
      {/* Header & Controls */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <h4 className="text-sm font-semibold text-foreground">{t('quarterly.priceHistoryTitle')}</h4>
          {isFetching && data && (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-hidden="true" />
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Timeframe buttons */}
          <div
            className="flex flex-wrap rounded-md border border-border bg-card p-0.5"
            role="group"
            aria-label={t('quarterly.priceRangeAria')}
            title={t('quarterly.priceShortcutHint')}
          >
            {RANGES.map((r) => (
              <Button
                key={r.value}
                type="button"
                variant={range === r.value ? 'secondary' : 'ghost'}
                size="sm"
                onClick={() => setRange(r.value)}
                aria-pressed={range === r.value}
                title={r.shortcut ? `${r.label} (${r.shortcut})` : r.label}
                className={cn(
                  'h-8 px-2.5 text-xs font-medium',
                  range === r.value
                    ? 'bg-primary text-primary-foreground hover:bg-primary/90 hover:text-primary-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                {r.label}
              </Button>
            ))}
          </div>

          {/* Adjusted | Raw toggle */}
          <div
            className="flex rounded-md border border-border bg-card p-0.5"
            role="group"
            aria-label={t('quarterly.priceSeriesAria')}
            title={t('quarterly.priceSeriesHint')}
          >
            <Button
              type="button"
              variant={series === 'adjusted' ? 'secondary' : 'ghost'}
              size="sm"
              onClick={() => setSeries('adjusted')}
              aria-pressed={series === 'adjusted'}
              className={cn(
                'h-8 px-2.5 text-xs font-medium',
                series === 'adjusted'
                  ? 'bg-secondary text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {t('quarterly.priceSeriesAdjusted')}
            </Button>
            <Button
              type="button"
              variant={series === 'raw' ? 'secondary' : 'ghost'}
              size="sm"
              onClick={() => setSeries('raw')}
              aria-pressed={series === 'raw'}
              className={cn(
                'h-8 px-2.5 text-xs font-medium',
                series === 'raw'
                  ? 'bg-secondary text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {t('quarterly.priceSeriesRaw')}
            </Button>
          </div>

          {/* Volume strip toggle */}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={toggleVolume}
            aria-pressed={showVolume}
            aria-label={t('quarterly.priceVolumeToggleAria')}
            title={`${t('quarterly.priceVolumeToggleAria')} (V)`}
            className={cn(
              'h-9 px-2.5 text-xs font-medium',
              showVolume
                ? 'border-border bg-secondary text-foreground'
                : 'border-border bg-card text-muted-foreground hover:text-foreground'
            )}
          >
            {t('quarterly.priceVolumeToggle')}
          </Button>
        </div>
      </div>

      {/* Cold-start loading / error / empty */}
      {isLoading && !data ? (
        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <Skeleton className="h-20 w-full rounded-lg" />
            <Skeleton className="h-20 w-full rounded-lg" />
            <Skeleton className="h-20 w-full rounded-lg" />
          </div>
          <Skeleton className="h-[260px] w-full rounded-lg" />
        </div>
      ) : isError && !data ? (
        <div className="rounded-lg border border-dashed border-border bg-card py-10 text-center text-sm text-muted-foreground">
          {error instanceof Error ? error.message : t('quarterly.priceError')}
        </div>
      ) : !stats || chartData.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border bg-card py-10 text-center text-sm text-muted-foreground">
          {t('quarterly.priceEmpty', { symbol })}
        </div>
      ) : (
        <>
          {/* Decision strip */}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {/* 52-Week Range Bar + Pill */}
            {position52w && (
              <div className="rounded-lg border border-border bg-card p-3">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-muted-foreground">{t('quarterly.price52wRange')}</span>
                  <Badge variant="outline" className={cn('px-2 py-0 text-xs font-medium', position52w.pill.cls)}>
                    {position52w.pill.label}
                  </Badge>
                </div>
                <div className="relative mb-1.5 h-2 w-full rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-primary/25"
                    style={{ width: `${position52w.pct}%` }}
                  />
                  <span
                    className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-card bg-primary shadow-sm"
                    style={{ left: `${position52w.pct}%` }}
                    aria-hidden="true"
                  />
                </div>
                <div className="flex items-center justify-between font-mono text-xs text-muted-foreground">
                  <span>{fmtMoney(position52w.low, true)}</span>
                  <span className="font-semibold text-foreground">{position52w.pct.toFixed(0)}%</span>
                  <span>{fmtMoney(position52w.high, true)}</span>
                </div>
              </div>
            )}

            {/* % vs All-Time High */}
            <div className="rounded-lg border border-border bg-card p-3">
              <p className="text-xs font-medium text-muted-foreground">{t('quarterly.priceVsAth')}</p>
              <p
                className={cn(
                  'mt-1 font-mono text-xl font-bold',
                  effectivePctFromAth != null && effectivePctFromAth >= -5
                    ? 'text-success'
                    : effectivePctFromAth != null && effectivePctFromAth <= -30
                      ? 'text-destructive'
                      : 'text-foreground'
                )}
              >
                {effectivePctFromAth != null ? fmtPercent(effectivePctFromAth, 1) : '-'}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {t('quarterly.priceAthSub', {
                  price: fmtMoney(stats.allTimeHigh, true),
                  date: fmtDate(stats.allTimeHighDate),
                })}
              </p>
            </div>

            {/* 3Y Price Percentile */}
            <div className="rounded-lg border border-border bg-card p-3">
              <p className="text-xs font-medium text-muted-foreground">{t('quarterly.pricePercentile3y')}</p>
              <p className="mt-1 font-mono text-xl font-bold text-foreground">
                {stats.percentile3y != null ? `${stats.percentile3y.toFixed(1)}%` : '-'}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {stats.percentile3y != null
                  ? t('quarterly.pricePercentile3ySub', { pct: stats.percentile3y.toFixed(0) })
                  : '-'}
              </p>
            </div>
          </div>

          {/* Legend for reference lines */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-1 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block w-4 border-t border-dashed border-muted-foreground" />
              {show52wLines ? t('quarterly.price52wHigh') : t('quarterly.pricePeriodHigh')}:{' '}
              <span className="font-mono font-medium text-foreground">
                {fmtMoney(show52wLines ? stats.high52w : periodHigh, true)}
              </span>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block w-4 border-t border-dashed border-muted-foreground" />
              {show52wLines ? t('quarterly.price52wLow') : t('quarterly.pricePeriodLow')}:{' '}
              <span className="font-mono font-medium text-foreground">
                {fmtMoney(show52wLines ? stats.low52w : periodLow, true)}
              </span>
            </span>
            {avgCost != null && avgCost > 0 && (
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-4 border-t-2 border-dashed" style={{ borderColor: CHART.caution }} />
                {t('quarterly.priceAvgCostLine')}:{' '}
                <span className="font-mono font-medium text-foreground">{fmtMoney(avgCost, true)}</span>
              </span>
            )}
            {isWeeklyBucketed && (
              <span className="ml-auto text-[11px] text-muted-foreground">
                {t('quarterly.priceWeeklyNote', { days: fmtNumber(slicedPrices.length) })}
              </span>
            )}
          </div>

          {/* Chart */}
          <div className="h-[270px] w-full rounded-lg border border-border bg-card p-2 sm:h-[300px] sm:p-3">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartData} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={lineColor} stopOpacity={0.22} />
                    <stop offset="95%" stopColor={lineColor} stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid {...gridProps} />
                <XAxis
                  dataKey="date"
                  tick={axisTick}
                  axisLine={axisLine}
                  tickLine={false}
                  minTickGap={36}
                  tickFormatter={formatXTick}
                />
                <YAxis
                  yAxisId="price"
                  width={54}
                  tick={axisTick}
                  axisLine={false}
                  tickLine={false}
                  domain={yDomain}
                  tickFormatter={(v: number) => fmtAxisCompact(v)}
                />
                {showVolume && hasVolume && (
                  <YAxis
                    yAxisId="volume"
                    orientation="right"
                    hide
                    domain={[0, (maxVol: number) => Math.max(maxVol * 5, 1)]}
                  />
                )}
                <Tooltip
                  content={({ active, payload }) => (
                    <PriceTooltip active={active} payload={payload} allTimeHigh={stats.allTimeHigh} t={t} />
                  )}
                  cursor={{ stroke: CHART.axis, strokeDasharray: '3 3', strokeOpacity: 0.5 }}
                />

                {showVolume && hasVolume && (
                  <Bar
                    yAxisId="volume"
                    dataKey="volume"
                    fill={CHART.axis}
                    fillOpacity={0.18}
                    isAnimationActive={false}
                  />
                )}

                <ReferenceLine
                  yAxisId="price"
                  y={show52wLines ? stats.high52w : (periodHigh ?? undefined)}
                  stroke={CHART.axis}
                  strokeDasharray="4 4"
                  strokeOpacity={0.75}
                  label={{
                    value: show52wLines ? t('quarterly.price52wHigh') : t('quarterly.pricePeriodHigh'),
                    position: 'insideTopRight',
                    dy: -15,
                    fill: CHART.axis,
                    fontSize: 10,
                  }}
                />
                <ReferenceLine
                  yAxisId="price"
                  y={show52wLines ? stats.low52w : (periodLow ?? undefined)}
                  stroke={CHART.axis}
                  strokeDasharray="4 4"
                  strokeOpacity={0.75}
                  label={{
                    value: show52wLines ? t('quarterly.price52wLow') : t('quarterly.pricePeriodLow'),
                    position: 'insideBottomRight',
                    dy: -2,
                    fill: CHART.axis,
                    fontSize: 10,
                  }}
                />
                {avgCost != null && avgCost > 0 && (
                  <ReferenceLine
                    yAxisId="price"
                    y={avgCost}
                    stroke={CHART.caution}
                    strokeWidth={1.5}
                    strokeDasharray="6 3"
                    ifOverflow="extendDomain"
                    label={{
                      value: t('quarterly.priceAvgCostLine'),
                      position: 'insideTopLeft',
                      dy: -15,
                      fill: CHART.caution,
                      fontSize: 10,
                    }}
                  />
                )}

                <Area
                  yAxisId="price"
                  type="monotone"
                  dataKey="close"
                  stroke={lineColor}
                  strokeWidth={2}
                  fill={`url(#${gradientId})`}
                  dot={false}
                  activeDot={{ r: 4, strokeWidth: 2, stroke: lineColor, fill: CHART.card }}
                  isAnimationActive={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </div>
  );
};
