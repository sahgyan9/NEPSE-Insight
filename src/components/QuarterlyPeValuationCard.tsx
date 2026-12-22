// src/components/QuarterlyPeValuationCard.tsx
// Dedicated P/E valuation card comparing current/quarterly P/E against
// positive-quarter historical median, P25-P75 band, sector median, and EPS growth.

import { useMemo, useState } from 'react';
import {
  ComposedChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
  ReferenceArea,
  ResponsiveContainer,
} from 'recharts';
import {
  TrendingDown,
  TrendingUp,
  AlertTriangle,
  AlertCircle,
  CheckCircle2,
  Minus,
  Info,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Tooltip as UiTooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import {
  analyzePeValuation,
  type PeDataPoint,
  type PeVerdictCode,
} from '@/lib/peValuation';
import type { QuarterRecord, QuarterlyValuationContext } from '@/types/quarterly';

interface QuarterlyPeValuationCardProps {
  symbol: string;
  quarters: QuarterRecord[];
  sector?: string | null;
  valuationContext?: QuarterlyValuationContext | null;
  livePrice?: number | null;
  livePe?: number | null;
  isLoadingValuation?: boolean;
}

const OUTLIER_CAP = 150;

const VERDICT_STYLES: Record<
  PeVerdictCode,
  { badge: string; border: string; icon: typeof CheckCircle2 }
> = {
  favorable: {
    badge: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30',
    border: 'border-emerald-500/20 bg-emerald-500/5',
    icon: TrendingDown,
  },
  value_trap_watch: {
    badge: 'bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30',
    border: 'border-amber-500/25 bg-amber-500/5',
    icon: AlertTriangle,
  },
  fair: {
    badge: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/30',
    border: 'border-border bg-muted/20',
    icon: Minus,
  },
  growth_premium: {
    badge: 'bg-sky-500/15 text-sky-700 dark:text-sky-400 border-sky-500/30',
    border: 'border-sky-500/20 bg-sky-500/5',
    icon: TrendingUp,
  },
  stretched: {
    badge: 'bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30',
    border: 'border-red-500/20 bg-red-500/5',
    icon: AlertCircle,
  },
  unreliable: {
    badge: 'bg-muted text-muted-foreground border-border',
    border: 'border-border bg-muted/20',
    icon: AlertCircle,
  },
};

const SOURCE_LABELS: Record<string, string> = {
  live_ltp: 'Live LTP / EPS TTM',
  live_api: 'Live Market Feed',
  snapshot: 'Fundamentals Snapshot',
  latest_quarter: 'Latest Quarter Report',
  none: 'Unavailable',
};

const fmtMultiple = (v: number | null | undefined): string =>
  v !== null && v !== undefined && Number.isFinite(v) ? `${v.toFixed(1)}x` : '—';

const fmtDelta = (discountPct: number | null): string => {
  if (discountPct === null || !Number.isFinite(discountPct)) return '—';
  if (Math.abs(discountPct) < 0.5) return 'At median';
  return discountPct > 0
    ? `${discountPct.toFixed(1)}% below`
    : `${Math.abs(discountPct).toFixed(1)}% above`;
};

interface ChartRow extends PeDataPoint {
  plotPe: number | null;
}

const PeChartTooltip = ({
  active,
  payload,
  medianPe,
  capOutliers,
}: {
  active?: boolean;
  payload?: Array<{ payload: ChartRow }>;
  medianPe: number | null;
  capOutliers: boolean;
}) => {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload;
  if (!row) return null;

  const vsMedian =
    row.rawPe !== null && row.rawPe > 0 && medianPe !== null && medianPe > 0
      ? ((medianPe - row.rawPe) / medianPe) * 100
      : null;

  return (
    <div className="bg-card border border-border rounded-lg p-3 shadow-xl text-xs space-y-1.5 min-w-[200px]">
      <div className="flex items-center justify-between gap-3 border-b border-border/60 pb-1.5">
        <span className="font-semibold text-foreground">{row.label}</span>
        {row.isLive && (
          <Badge variant="outline" className="text-[10px] px-1.5 py-0 border-amber-500/40 text-amber-400">
            Live
          </Badge>
        )}
      </div>

      <div className="flex justify-between gap-4">
        <span className="text-muted-foreground">P/E Ratio:</span>
        <span className="font-mono font-semibold text-primary">
          {row.isLoss
            ? `N/A (Loss${row.rawPe !== null ? `, ${row.rawPe.toFixed(1)}x` : ''})`
            : row.rawPe !== null
              ? `${row.rawPe.toFixed(2)}x`
              : '—'}
        </span>
      </div>

      {row.isOutlier && capOutliers && !row.isLoss && (
        <p className="text-[11px] text-amber-400">
          Plotted at {OUTLIER_CAP}x cap to preserve chart scale
        </p>
      )}

      {vsMedian !== null && (
        <div className="flex justify-between gap-4">
          <span className="text-muted-foreground">vs. Own Median:</span>
          <span
            className={`font-mono font-medium ${
              vsMedian >= 0 ? 'text-emerald-400' : 'text-red-400'
            }`}
          >
            {fmtDelta(vsMedian)}
          </span>
        </div>
      )}

      <div className="flex justify-between gap-4">
        <span className="text-muted-foreground">EPS TTM:</span>
        <span className="font-mono text-foreground">
          {row.epsTtm !== null ? `Rs ${row.epsTtm.toFixed(2)}` : '—'}
        </span>
      </div>

      {row.impliedPrice !== null && (
        <div className="flex justify-between gap-4">
          <span className="text-muted-foreground">
            {row.isLive ? 'Live LTP:' : 'Implied Price:'}
          </span>
          <span className="font-mono text-foreground">
            Rs {row.impliedPrice.toLocaleString('en-IN', { maximumFractionDigits: 1 })}
          </span>
        </div>
      )}

      {row.pbRatio !== null && (
        <div className="flex justify-between gap-4">
          <span className="text-muted-foreground">P/B Ratio:</span>
          <span className="font-mono text-foreground">{row.pbRatio.toFixed(2)}x</span>
        </div>
      )}
    </div>
  );
};

interface PeDotProps {
  cx?: number;
  cy?: number;
  index?: number;
  payload?: ChartRow;
}

const renderPeDot = (props: PeDotProps) => {
  const { cx, cy, payload, index } = props;
  if (cx === undefined || cy === undefined || payload?.plotPe === null || payload?.plotPe === undefined) {
    return <g key={`dot-empty-${index ?? 0}`} />;
  }

  if (payload.isLive) {
    return (
      <g key={`dot-live-${payload.label}`}>
        <circle cx={cx} cy={cy} r={7} fill="#f59e0b" fillOpacity={0.22} />
        <circle cx={cx} cy={cy} r={4.5} fill="#f59e0b" stroke="#080c0a" strokeWidth={1.5} />
      </g>
    );
  }

  if (payload.isOutlier) {
    return (
      <circle
        key={`dot-outlier-${payload.label}`}
        cx={cx}
        cy={cy}
        r={4}
        fill="#f59e0b"
        stroke="hsl(var(--primary))"
        strokeWidth={2}
      />
    );
  }

  return (
    <circle
      key={`dot-${payload.label}`}
      cx={cx}
      cy={cy}
      r={3.5}
      fill="hsl(var(--primary))"
      stroke="hsl(var(--background))"
      strokeWidth={1.5}
    />
  );
};

export const QuarterlyPeValuationCard = ({
  symbol,
  quarters,
  sector,
  valuationContext,
  livePrice,
  livePe,
  isLoadingValuation = false,
}: QuarterlyPeValuationCardProps) => {
  const [showEpsOverlay, setShowEpsOverlay] = useState(true);
  const [showSectorMedian, setShowSectorMedian] = useState(true);
  const [capOutliers, setCapOutliers] = useState(true);

  const analysis = useMemo(
    () =>
      analyzePeValuation({
        quarters,
        sector,
        valuationContext,
        livePrice,
        livePe,
        outlierCap: OUTLIER_CAP,
      }),
    [quarters, sector, valuationContext, livePrice, livePe]
  );

  const chartData: ChartRow[] = useMemo(
    () =>
      analysis.series.map((pt) => ({
        ...pt,
        plotPe:
          pt.rawPe !== null && pt.rawPe > 0
            ? capOutliers
              ? pt.chartPe
              : pt.rawPe
            : null,
      })),
    [analysis.series, capOutliers]
  );

  const hasChartPoints = chartData.some((d) => d.plotPe !== null);
  const hasEpsPoints = chartData.some((d) => d.epsTtm !== null);
  const sectorMedianPe = valuationContext?.sector_median_pe ?? null;
  const sectorPeerCount = valuationContext?.sector_peer_count ?? 0;
  const effectiveSectorName =
    valuationContext?.sector || sector || 'Sector';

  const yDomainMax = useMemo(() => {
    const vals: number[] = [];
    for (const d of chartData) {
      if (d.plotPe !== null) vals.push(d.plotPe);
    }
    if (analysis.medianPe !== null) vals.push(analysis.medianPe);
    if (showSectorMedian && sectorMedianPe !== null && (!capOutliers || sectorMedianPe <= OUTLIER_CAP)) {
      vals.push(sectorMedianPe);
    }
    if (vals.length === 0) return 50;
    const rawMax = Math.max(...vals);
    return Math.ceil(rawMax * 1.15);
  }, [chartData, analysis.medianPe, showSectorMedian, sectorMedianPe, capOutliers]);

  const verdictStyle = VERDICT_STYLES[analysis.verdict];
  const VerdictIcon = verdictStyle.icon;

  if (quarters.length === 0) {
    return null;
  }

  return (
    <div className="rounded-xl border border-border bg-card p-5 relative overflow-hidden">
      <div className="relative z-10 space-y-4">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <h3 className="font-semibold text-base">
              P/E Valuation vs. Historical &amp; Sector Median
            </h3>
            <TooltipProvider>
              <UiTooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    className="text-muted-foreground hover:text-foreground transition-colors"
                    aria-label="How P/E median valuation works"
                  >
                    <Info className="w-4 h-4" />
                  </button>
                </TooltipTrigger>
                <TooltipContent className="max-w-xs text-xs space-y-1.5 p-3">
                  <p className="font-semibold">Median P/E Framework</p>
                  <p>
                    Compares current P/E against the company&apos;s own positive-quarter
                    historical median and sector peers.
                  </p>
                  <p className="text-muted-foreground">
                    Negative/loss quarters are excluded from the median, and EPS growth is
                    checked alongside P/E to separate healthy valuation compression from
                    falling-earnings value traps.
                  </p>
                </TooltipContent>
              </UiTooltip>
            </TooltipProvider>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {isLoadingValuation && (
              <span className="text-xs text-muted-foreground">Syncing live price...</span>
            )}
            <Badge
              variant="outline"
              className={`gap-1.5 px-2.5 py-1 text-xs font-medium ${verdictStyle.badge}`}
            >
              <VerdictIcon className="w-3.5 h-3.5" />
              {analysis.verdictLabel}
            </Badge>
          </div>
        </div>

        {/* 4 Summary Tiles */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="rounded-lg border border-border/70 bg-background/50 p-3">
            <p className="text-[11px] text-muted-foreground uppercase tracking-wide">
              Current P/E
            </p>
            <p className="text-xl font-bold font-mono mt-0.5">
              {analysis.currentPe !== null && analysis.currentPe > 0
                ? fmtMultiple(analysis.currentPe)
                : analysis.currentPe !== null
                  ? 'N/A (Loss)'
                  : '—'}
            </p>
            <p className="text-[11px] text-muted-foreground mt-1 truncate">
              {SOURCE_LABELS[analysis.currentPeSource]}
              {analysis.earningsYieldPct !== null
                ? ` · EY ${analysis.earningsYieldPct.toFixed(1)}%`
                : ''}
            </p>
          </div>

          <div className="rounded-lg border border-border/70 bg-background/50 p-3">
            <p className="text-[11px] text-muted-foreground uppercase tracking-wide">
              Own Median P/E
            </p>
            <p className="text-xl font-bold font-mono mt-0.5 text-amber-600 dark:text-amber-400">
              {fmtMultiple(analysis.medianPe)}
            </p>
            <p className="text-[11px] text-muted-foreground mt-1">
              <span
                className={
                  analysis.discountToMedianPct !== null
                    ? analysis.discountToMedianPct >= 0
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : 'text-red-600 dark:text-red-400 font-medium'
                    : ''
                }
              >
                {fmtDelta(analysis.discountToMedianPct)}
              </span>
              {analysis.p25Pe !== null && analysis.p75Pe !== null
                ? ` · IQR ${analysis.p25Pe.toFixed(0)}–${analysis.p75Pe.toFixed(0)}x`
                : ` · ${analysis.validPositiveCount} pos. Qs`}
            </p>
          </div>

          <div className="rounded-lg border border-border/70 bg-background/50 p-3">
            <p className="text-[11px] text-muted-foreground uppercase tracking-wide">
              Sector Median P/E
            </p>
            <p className="text-xl font-bold font-mono mt-0.5 text-sky-600 dark:text-sky-400">
              {fmtMultiple(sectorMedianPe)}
            </p>
            <p className="text-[11px] text-muted-foreground mt-1 truncate">
              <span
                className={
                  analysis.discountToSectorPct !== null
                    ? analysis.discountToSectorPct >= 0
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : 'text-red-600 dark:text-red-400 font-medium'
                    : ''
                }
              >
                {fmtDelta(analysis.discountToSectorPct)}
              </span>
              {sectorPeerCount > 0
                ? ` · ${effectiveSectorName} (${sectorPeerCount})`
                : ` · ${effectiveSectorName}`}
            </p>
          </div>

          <div className="rounded-lg border border-border/70 bg-background/50 p-3">
            <p className="text-[11px] text-muted-foreground uppercase tracking-wide">
              EPS &amp; Quality Check
            </p>
            <p className="text-xl font-bold font-mono mt-0.5">
              {analysis.latestEpsTtm !== null
                ? `Rs ${analysis.latestEpsTtm.toFixed(1)}`
                : '—'}
            </p>
            <p className="text-[11px] text-muted-foreground mt-1 truncate">
              {analysis.epsGrowthYoY !== null ? (
                <span
                  className={
                    analysis.epsGrowthYoY >= 0
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : 'text-red-600 dark:text-red-400 font-medium'
                  }
                >
                  {analysis.epsGrowthYoY >= 0 ? '+' : ''}
                  {analysis.epsGrowthYoY.toFixed(1)}% YoY
                </span>
              ) : (
                'YoY —'
              )}
              {analysis.latestPbRatio !== null
                ? ` · P/B ${analysis.latestPbRatio.toFixed(2)}x`
                : ''}
              {analysis.pegRatio !== null
                ? ` · PEG ${analysis.pegRatio.toFixed(2)}`
                : ''}
            </p>
          </div>
        </div>

        {/* Chart Controls */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {hasEpsPoints && (
              <Button
                type="button"
                size="sm"
                variant={showEpsOverlay ? 'secondary' : 'outline'}
                className="h-7 text-xs"
                onClick={() => setShowEpsOverlay((v) => !v)}
              >
                Overlay EPS TTM
              </Button>
            )}
            {sectorMedianPe !== null && (
              <Button
                type="button"
                size="sm"
                variant={showSectorMedian ? 'secondary' : 'outline'}
                className="h-7 text-xs"
                onClick={() => setShowSectorMedian((v) => !v)}
              >
                Sector Median
              </Button>
            )}
            {analysis.extremeOutlierCount > 0 && (
              <Button
                type="button"
                size="sm"
                variant={capOutliers ? 'secondary' : 'outline'}
                className="h-7 text-xs"
                onClick={() => setCapOutliers((v) => !v)}
              >
                Cap Spikes (&gt;{OUTLIER_CAP}x)
              </Button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-0.5 bg-primary inline-block" /> P/E Ratio
            </span>
            {analysis.medianPe !== null && (
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-0.5 border-t border-dashed border-amber-400 inline-block" />
                Own Median ({analysis.medianPe.toFixed(1)}x)
              </span>
            )}
            {showSectorMedian && sectorMedianPe !== null && (
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-0.5 border-t border-dotted border-sky-400 inline-block" />
                Sector ({sectorMedianPe.toFixed(1)}x)
              </span>
            )}
            {showEpsOverlay && hasEpsPoints && (
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-0.5 bg-violet-400 inline-block" /> EPS TTM (Rs)
              </span>
            )}
          </div>
        </div>

        {/* Chart */}
        {hasChartPoints ? (
          <div className="h-[290px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={chartData}
                margin={{ top: 10, right: showEpsOverlay && hasEpsPoints ? 12 : 16, left: 4, bottom: 5 }}
              >
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="hsl(var(--border))"
                  opacity={0.45}
                />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))' }}
                  tickLine={false}
                  axisLine={false}
                />
                <YAxis
                  yAxisId="pe"
                  orientation="left"
                  domain={[0, yDomainMax]}
                  tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))' }}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v) => `${v}x`}
                />
                {showEpsOverlay && hasEpsPoints && (
                  <YAxis
                    yAxisId="eps"
                    orientation="right"
                    tick={{ fontSize: 11, fill: '#a78bfa' }}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(v) => `Rs ${v}`}
                  />
                )}
                <Tooltip
                  content={
                    <PeChartTooltip
                      medianPe={analysis.medianPe}
                      capOutliers={capOutliers}
                    />
                  }
                />

                {analysis.p25Pe !== null &&
                  analysis.p75Pe !== null &&
                  analysis.validPositiveCount >= 3 && (
                    <ReferenceArea
                      yAxisId="pe"
                      y1={analysis.p25Pe}
                      y2={Math.min(analysis.p75Pe, yDomainMax)}
                      fill="hsl(var(--primary))"
                      fillOpacity={0.07}
                      ifOverflow="extendDomain"
                    />
                  )}

                {analysis.medianPe !== null && (
                  <ReferenceLine
                    yAxisId="pe"
                    y={analysis.medianPe}
                    stroke="#f59e0b"
                    strokeDasharray="5 4"
                    strokeWidth={1.75}
                    label={{
                      value: `Median ${analysis.medianPe.toFixed(1)}x`,
                      position: 'insideTopRight',
                      fill: '#fbbf24',
                      fontSize: 11,
                    }}
                  />
                )}

                {showSectorMedian && sectorMedianPe !== null && (
                  <ReferenceLine
                    yAxisId="pe"
                    y={sectorMedianPe}
                    stroke="#38bdf8"
                    strokeDasharray="2 3"
                    strokeWidth={1.5}
                    label={{
                      value: `Sector ${sectorMedianPe.toFixed(1)}x`,
                      position: 'insideBottomRight',
                      fill: '#38bdf8',
                      fontSize: 11,
                    }}
                  />
                )}

                {showEpsOverlay && hasEpsPoints && (
                  <Line
                    yAxisId="eps"
                    type="monotone"
                    dataKey="epsTtm"
                    name="EPS TTM"
                    stroke="#a78bfa"
                    strokeWidth={1.75}
                    strokeDasharray="3 2"
                    dot={{ r: 2.5, fill: '#a78bfa' }}
                    connectNulls
                  />
                )}

                <Line
                  yAxisId="pe"
                  type="monotone"
                  dataKey="plotPe"
                  name="P/E Ratio"
                  stroke="hsl(var(--primary))"
                  strokeWidth={2.5}
                  dot={renderPeDot}
                  activeDot={{ r: 5.5 }}
                  connectNulls={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="h-[180px] flex items-center justify-center rounded-lg border border-dashed border-border text-sm text-muted-foreground text-center px-4">
            No positive-earnings quarters are available to plot a historical P/E curve for{' '}
            {symbol}. Review P/B, book value, and revenue trends below instead.
          </div>
        )}

        {/* Diagnostic Rationale & Caveats */}
        <div className={`rounded-lg border p-3.5 text-xs space-y-2 ${verdictStyle.border}`}>
          <p className="font-semibold text-foreground text-sm">{analysis.headline}</p>
          <p className="text-muted-foreground leading-relaxed">{analysis.rationale}</p>
          {analysis.warnings.length > 0 && (
            <ul className="space-y-1 pt-1 border-t border-border/50 text-[11px] text-muted-foreground list-disc pl-4">
              {analysis.warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
};
