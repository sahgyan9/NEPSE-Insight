// src/lib/peValuation.ts
// Pure, side-effect-free P/E valuation analysis engine for NEPSE quarterly data.

import type { QuarterRecord, QuarterlyValuationContext } from '@/types/quarterly';

export type PeVerdictCode =
  | 'favorable'
  | 'value_trap_watch'
  | 'fair'
  | 'growth_premium'
  | 'stretched'
  | 'unreliable';

export interface PeDataPoint {
  label: string;
  fy: string;
  quarter: number;
  rawPe: number | null;
  chartPe: number | null;
  epsTtm: number | null;
  pbRatio: number | null;
  impliedPrice: number | null;
  isLoss: boolean;
  isOutlier: boolean;
  isLive?: boolean;
}

export interface PeValuationAnalysis {
  series: PeDataPoint[];
  currentPe: number | null;
  currentPeSource: 'live_ltp' | 'live_api' | 'snapshot' | 'latest_quarter' | 'none';
  latestEpsTtm: number | null;
  latestBvps: number | null;
  latestRoeTtm: number | null;
  latestPbRatio: number | null;
  epsGrowthYoY: number | null;
  pegRatio: number | null;
  earningsYieldPct: number | null;
  /** Median of positive quarterly P/Es (excludes any appended live point). */
  medianPe: number | null;
  p25Pe: number | null;
  p75Pe: number | null;
  minPe: number | null;
  maxPe: number | null;
  totalQuarters: number;
  validPositiveCount: number;
  lossQuarterCount: number;
  extremeOutlierCount: number;
  /** Positive = trading below historical median (discount); negative = above median (premium). */
  discountToMedianPct: number | null;
  /** Positive = trading below sector median (discount); negative = above sector median (premium). */
  discountToSectorPct: number | null;
  verdict: PeVerdictCode;
  verdictLabel: string;
  headline: string;
  rationale: string;
  isBfiOrInsurance: boolean;
  warnings: string[];
}

export interface AnalyzePeValuationInput {
  quarters: QuarterRecord[];
  sector?: string | null;
  valuationContext?: QuarterlyValuationContext | null;
  livePrice?: number | null;
  livePe?: number | null;
  outlierCap?: number;
}

const DEFAULT_OUTLIER_CAP = 150;

function finiteOrNull(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function isPositive(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

/** Extract the starting Nepali fiscal year integer (e.g. "2082-83" -> 2082). */
export function parseFyStart(fy: string | null | undefined): number | null {
  if (!fy) return null;
  const match = fy.match(/(\d{4})/);
  if (!match) return null;
  const parsed = Number.parseInt(match[1], 10);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Sort quarters chronologically ascending by fiscal year start, then quarter number. */
export function sortQuartersChronologically(quarters: QuarterRecord[]): QuarterRecord[] {
  return [...quarters].sort((a, b) => {
    const fyA = parseFyStart(a.fy);
    const fyB = parseFyStart(b.fy);
    if (fyA !== null && fyB !== null && fyA !== fyB) {
      return fyA - fyB;
    }
    if (a.fy !== b.fy) {
      return a.fy.localeCompare(b.fy);
    }
    return (a.quarter ?? 0) - (b.quarter ?? 0);
  });
}

/**
 * Compute a linear-interpolation quantile (R-7 / PERCENTILE.INC) on a pre-sorted
 * ascending numeric array. Returns null when the array is empty.
 */
export function computeQuantile(sortedAsc: number[], q: number): number | null {
  const n = sortedAsc.length;
  if (n === 0) return null;
  if (n === 1) return sortedAsc[0];

  const clampedQ = Math.min(1, Math.max(0, q));
  const pos = (n - 1) * clampedQ;
  const lower = Math.floor(pos);
  const upper = Math.ceil(pos);
  const weight = pos - lower;
  return sortedAsc[lower] + weight * (sortedAsc[upper] - sortedAsc[lower]);
}

/** Detect banking, development bank, finance, microfinance, or insurance sectors. */
export function isBfiOrInsuranceSector(sector: string | null | undefined): boolean {
  if (!sector) return false;
  const normalized = sector.toLowerCase();
  return (
    normalized.includes('bank') ||
    normalized.includes('bfi') ||
    normalized.includes('microfinance') ||
    normalized.includes('finance') ||
    normalized.includes('insurance')
  );
}

/**
 * Resolve YoY TTM EPS growth (%): prefers `latestQ.yoy?.eps_ttm`, falling back to
 * comparing against the matching quarter in `(fy_start - 1)`.
 */
export function resolveEpsGrowthYoY(
  sortedQuarters: QuarterRecord[],
  latestQ: QuarterRecord | null
): number | null {
  if (!latestQ) return null;

  const direct = finiteOrNull(latestQ.yoy?.eps_ttm);
  if (direct !== null) return direct;

  const currEps = finiteOrNull(latestQ.computed?.eps_ttm);
  const currFyStart = parseFyStart(latestQ.fy);
  if (currEps === null || currFyStart === null) return null;

  const prevQ = sortedQuarters.find(
    (q) => parseFyStart(q.fy) === currFyStart - 1 && q.quarter === latestQ.quarter
  );
  const prevEps = finiteOrNull(prevQ?.computed?.eps_ttm);
  if (prevEps === null || prevEps === 0) return null;

  return ((currEps - prevEps) / Math.abs(prevEps)) * 100;
}

function buildQuarterPoint(q: QuarterRecord, outlierCap: number): PeDataPoint {
  const rawPe = finiteOrNull(q.computed?.pe_ratio);
  const epsTtm = finiteOrNull(q.computed?.eps_ttm);
  const pbRatio = finiteOrNull(q.computed?.pb_ratio);
  const bvps = finiteOrNull(q.computed?.bvps);

  const isLoss =
    (rawPe !== null && rawPe <= 0) ||
    (epsTtm !== null && epsTtm <= 0);
  const isOutlier = rawPe !== null && rawPe > outlierCap;
  const chartPe =
    rawPe !== null && rawPe > 0 ? Math.min(rawPe, outlierCap) : null;

  let impliedPrice: number | null = null;
  if (isPositive(rawPe) && isPositive(epsTtm)) {
    impliedPrice = rawPe * epsTtm;
  } else if (isPositive(pbRatio) && isPositive(bvps)) {
    impliedPrice = pbRatio * bvps;
  }

  const label =
    q.quarter_label?.trim() ||
    `Q${q.quarter} FY ${(q.fy || '').replace('-', '/')}`;

  return {
    label,
    fy: q.fy,
    quarter: q.quarter,
    rawPe,
    chartPe,
    epsTtm,
    pbRatio,
    impliedPrice,
    isLoss,
    isOutlier,
  };
}

function resolveCurrentPe(
  livePrice: number | null,
  livePe: number | null,
  latestEpsTtm: number | null,
  valuationContext: QuarterlyValuationContext | null | undefined,
  latestQ: QuarterRecord | null
): { currentPe: number | null; currentPeSource: PeValuationAnalysis['currentPeSource'] } {
  const snapshot = valuationContext?.snapshot ?? null;
  const snapshotPe =
    finiteOrNull(snapshot?.pe_ratio) ??
    (isPositive(snapshot?.ltp) && isPositive(snapshot?.eps)
      ? snapshot.ltp / snapshot.eps
      : null);
  const latestQuarterPe = finiteOrNull(latestQ?.computed?.pe_ratio);

  if (isPositive(livePrice) && isPositive(latestEpsTtm)) {
    return { currentPe: livePrice / latestEpsTtm, currentPeSource: 'live_ltp' };
  }
  if (isPositive(livePe)) {
    return { currentPe: livePe, currentPeSource: 'live_api' };
  }
  if (isPositive(snapshotPe)) {
    return { currentPe: snapshotPe, currentPeSource: 'snapshot' };
  }
  if (isPositive(latestQuarterPe)) {
    return { currentPe: latestQuarterPe, currentPeSource: 'latest_quarter' };
  }

  // Non-positive fallback so negative/zero earnings surface explicitly as unreliable
  if (isPositive(livePrice) && latestEpsTtm !== null && latestEpsTtm < 0) {
    return { currentPe: livePrice / latestEpsTtm, currentPeSource: 'live_ltp' };
  }
  if (livePe !== null) {
    return { currentPe: livePe, currentPeSource: 'live_api' };
  }
  if (snapshotPe !== null) {
    return { currentPe: snapshotPe, currentPeSource: 'snapshot' };
  }
  if (latestQuarterPe !== null) {
    return { currentPe: latestQuarterPe, currentPeSource: 'latest_quarter' };
  }

  return { currentPe: null, currentPeSource: 'none' };
}

function shouldAppendLivePoint(
  liveDerivedPe: number | null,
  latestQuarterlyPe: number | null
): liveDerivedPe is number {
  if (!isPositive(liveDerivedPe)) return false;
  if (!isPositive(latestQuarterlyPe)) return true;

  const relDiff = Math.abs(liveDerivedPe - latestQuarterlyPe) / latestQuarterlyPe;
  const absDiff = Math.abs(liveDerivedPe - latestQuarterlyPe);
  return relDiff >= 0.01 || absDiff >= 0.25;
}

function computeDiscountPct(current: number | null, baseline: number | null): number | null {
  if (!isPositive(current) || !isPositive(baseline)) return null;
  return ((baseline - current) / baseline) * 100;
}

function formatPct(value: number): string {
  return `${Math.abs(value).toFixed(1)}%`;
}

function buildVerdict(params: {
  currentPe: number | null;
  medianPe: number | null;
  validPositiveCount: number;
  epsGrowthYoY: number | null;
  pegRatio: number | null;
  latestRoeTtm: number | null;
  discountToMedianPct: number | null;
  discountToSectorPct: number | null;
  sectorMedianPe: number | null;
}): {
  verdict: PeVerdictCode;
  verdictLabel: string;
  headline: string;
  rationale: string;
} {
  const {
    currentPe,
    medianPe,
    validPositiveCount,
    epsGrowthYoY,
    pegRatio,
    latestRoeTtm,
    discountToMedianPct,
    discountToSectorPct,
    sectorMedianPe,
  } = params;

  const sectorClause =
    sectorMedianPe !== null && discountToSectorPct !== null
      ? ` Compared with the sector median (${sectorMedianPe.toFixed(1)}x), it trades at a ${formatPct(discountToSectorPct)} ${discountToSectorPct >= 0 ? 'discount' : 'premium'}.`
      : '';

  if (currentPe === null || currentPe <= 0 || validPositiveCount < 3 || medianPe === null) {
    if (currentPe !== null && currentPe <= 0) {
      return {
        verdict: 'unreliable',
        verdictLabel: 'Negative or Zero Earnings',
        headline: 'P/E multiple is not meaningful due to negative or zero TTM earnings',
        rationale:
          'When trailing 12-month earnings are zero or negative, P/E cannot anchor fair value. Rely on P/B, balance-sheet strength, and earnings recovery trajectory instead.' +
          sectorClause,
      };
    }
    if (currentPe === null) {
      return {
        verdict: 'unreliable',
        verdictLabel: 'Insufficient Data',
        headline: 'Current P/E unavailable for valuation assessment',
        rationale:
          'Neither a live price with positive TTM EPS nor a valid P/E snapshot is available to benchmark against historical multiples.',
      };
    }
    return {
      verdict: 'unreliable',
      verdictLabel: 'Insufficient History',
      headline: `Current P/E is ${currentPe.toFixed(1)}x with only ${validPositiveCount} positive quarter(s)`,
      rationale:
        'At least 3 positive-P/E quarters are required to establish a reliable historical median baseline.' +
        sectorClause,
    };
  }

  const ratio = currentPe / medianPe;
  const medianDiffPct = discountToMedianPct ?? ((medianPe - currentPe) / medianPe) * 100;

  if (ratio < 0.95) {
    if (epsGrowthYoY !== null && epsGrowthYoY < -5) {
      return {
        verdict: 'value_trap_watch',
        verdictLabel: 'Below Median, Falling EPS',
        headline: `At ${currentPe.toFixed(1)}x vs. ${medianPe.toFixed(1)}x median (${formatPct(medianDiffPct)} below), while TTM EPS fell ${formatPct(epsGrowthYoY)} YoY`,
        rationale:
          `The multiple sits ${formatPct(medianDiffPct)} below its historical median, but trailing EPS declined ${formatPct(epsGrowthYoY)} YoY. Verify whether earnings contraction is cyclical or structural before treating the discount as cheap.` +
          sectorClause,
      };
    }

    const growing = epsGrowthYoY !== null && epsGrowthYoY > 5;
    const verdictLabel = growing
      ? 'Below Median + Growing EPS'
      : 'Below Historical Median';
    const growthNote =
      epsGrowthYoY !== null
        ? ` alongside ${epsGrowthYoY >= 0 ? '+' : ''}${epsGrowthYoY.toFixed(1)}% YoY TTM EPS growth`
        : '';

    return {
      verdict: 'favorable',
      verdictLabel,
      headline: `Trading at ${currentPe.toFixed(1)}x vs. ${medianPe.toFixed(1)}x median (${formatPct(medianDiffPct)} discount)`,
      rationale:
        `Shares trade ${formatPct(medianDiffPct)} below their historical median P/E of ${medianPe.toFixed(1)}x${growthNote}.${sectorClause}`,
    };
  }

  if (ratio <= 1.05) {
    return {
      verdict: 'fair',
      verdictLabel: 'Near Historical Median',
      headline: `Trading near historical median at ${currentPe.toFixed(1)}x (median ${medianPe.toFixed(1)}x)`,
      rationale:
        `Current P/E is within 5% of the ${medianPe.toFixed(1)}x historical median, indicating valuation in line with its past trading range.` +
        sectorClause,
    };
  }

  const hasGrowthSupport =
    (pegRatio !== null && pegRatio > 0 && pegRatio <= 1.5) ||
    (epsGrowthYoY !== null && epsGrowthYoY >= 15 && (latestRoeTtm ?? 0) >= 12);

  if (hasGrowthSupport) {
    const supportParts: string[] = [];
    if (epsGrowthYoY !== null) supportParts.push(`${epsGrowthYoY.toFixed(1)}% YoY EPS growth`);
    if (pegRatio !== null) supportParts.push(`PEG ${pegRatio.toFixed(2)}`);
    if (latestRoeTtm !== null) supportParts.push(`ROE ${latestRoeTtm.toFixed(1)}%`);

    return {
      verdict: 'growth_premium',
      verdictLabel: 'Premium with Growth Support',
      headline: `Trading at ${currentPe.toFixed(1)}x (${formatPct(medianDiffPct)} above ${medianPe.toFixed(1)}x median), backed by earnings growth`,
      rationale:
        `Although priced ${formatPct(medianDiffPct)} above its ${medianPe.toFixed(1)}x historical median, fundamentals show support (${supportParts.join(', ')}).` +
        sectorClause,
    };
  }

  return {
    verdict: 'stretched',
    verdictLabel: 'Above Historical Median',
    headline: `Trading at ${currentPe.toFixed(1)}x vs. ${medianPe.toFixed(1)}x median (${formatPct(medianDiffPct)} premium)`,
    rationale:
      `Current P/E stands ${formatPct(medianDiffPct)} above its historical median of ${medianPe.toFixed(1)}x without strong PEG or growth-ROE backing.${sectorClause}`,
  };
}

function buildWarnings(params: {
  totalQuarters: number;
  validPositiveCount: number;
  lossQuarterCount: number;
  extremeOutlierCount: number;
  outlierCap: number;
  isBfiOrInsurance: boolean;
  latestPbRatio: number | null;
  latestRoeTtm: number | null;
  valuationContext: QuarterlyValuationContext | null | undefined;
}): string[] {
  const {
    totalQuarters,
    validPositiveCount,
    lossQuarterCount,
    extremeOutlierCount,
    outlierCap,
    isBfiOrInsurance,
    latestPbRatio,
    latestRoeTtm,
    valuationContext,
  } = params;

  const warnings: string[] = [];

  if (totalQuarters > 0 && validPositiveCount < 3) {
    warnings.push(
      `Only ${validPositiveCount} positive-P/E quarter(s) available; at least 3 are needed for a reliable historical baseline.`
    );
  } else if (totalQuarters > 0 && totalQuarters <= 8) {
    const years = totalQuarters / 4;
    const yearLabel = Number.isInteger(years) ? `${years}` : years.toFixed(1);
    warnings.push(
      `Short ${totalQuarters}-quarter (${yearLabel}-year) window; historical P/E bands may reflect a single market cycle.`
    );
  }

  if (lossQuarterCount > 0) {
    warnings.push(
      `${lossQuarterCount} non-positive P/E / loss quarter(s) excluded from median, IQR bands, and chart line.`
    );
  }

  if (extremeOutlierCount > 0) {
    warnings.push(
      `${extremeOutlierCount} quarter(s) exceeded ${outlierCap}x P/E due to near-zero TTM EPS; chart values are capped at ${outlierCap}x while median remains unskewed.`
    );
  }

  if (isBfiOrInsurance) {
    const sectorPb = finiteOrNull(valuationContext?.sector_median_pb);
    if (latestPbRatio !== null) {
      const pbPart = `P/B ${latestPbRatio.toFixed(2)}x${sectorPb !== null ? ` vs. sector ${sectorPb.toFixed(2)}x` : ''}`;
      const roePart = latestRoeTtm !== null ? ` and ROE ${latestRoeTtm.toFixed(1)}%` : '';
      warnings.push(
        `For banking, finance, and insurance stocks, weigh P/E alongside ${pbPart}${roePart}.`
      );
    } else {
      warnings.push(
        'For banking, finance, and insurance stocks, evaluate P/E alongside P/B and ROE rather than earnings multiples alone.'
      );
    }
  }

  if (
    valuationContext &&
    isPositive(valuationContext.sector_median_pe) &&
    valuationContext.sector_peer_count > 0 &&
    valuationContext.sector_peer_count < 3
  ) {
    warnings.push(
      `Sector median P/E is based on a small peer sample (${valuationContext.sector_peer_count} peer(s)).`
    );
  }

  return warnings;
}

/**
 * Analyze historical quarterly P/E trends, current valuation multiple,
 * growth support, sector comparison, and risk caveats.
 */
export function analyzePeValuation(input: AnalyzePeValuationInput): PeValuationAnalysis {
  const {
    quarters,
    sector = null,
    valuationContext = null,
    livePrice = null,
    livePe = null,
    outlierCap = DEFAULT_OUTLIER_CAP,
  } = input;

  const sortedQuarters = sortQuartersChronologically(quarters ?? []);
  const latestQ =
    sortedQuarters.length > 0 ? sortedQuarters[sortedQuarters.length - 1] : null;

  const historicalPoints = sortedQuarters.map((q) => buildQuarterPoint(q, outlierCap));
  const positiveHistoricalPes = historicalPoints
    .map((p) => p.rawPe)
    .filter((pe): pe is number => isPositive(pe))
    .sort((a, b) => a - b);

  const snapshot = valuationContext?.snapshot ?? null;
  const latestEpsTtm =
    finiteOrNull(latestQ?.computed?.eps_ttm) ?? finiteOrNull(snapshot?.eps);
  const latestBvps =
    finiteOrNull(latestQ?.computed?.bvps) ?? finiteOrNull(snapshot?.book_value);
  const latestRoeTtm = finiteOrNull(latestQ?.computed?.roe_ttm);

  const cleanLivePrice = finiteOrNull(livePrice);
  const cleanLivePe = finiteOrNull(livePe);

  const latestPbRatio =
    isPositive(cleanLivePrice) && isPositive(latestBvps)
      ? cleanLivePrice / latestBvps
      : finiteOrNull(latestQ?.computed?.pb_ratio) ?? finiteOrNull(snapshot?.pb_ratio);

  const { currentPe, currentPeSource } = resolveCurrentPe(
    cleanLivePrice,
    cleanLivePe,
    latestEpsTtm,
    valuationContext,
    latestQ
  );

  // Append optional 'Live' point when live price/PE yields a meaningful positive delta
  const liveCandidatePe =
    isPositive(cleanLivePrice) && isPositive(latestEpsTtm)
      ? cleanLivePrice / latestEpsTtm
      : isPositive(cleanLivePe)
        ? cleanLivePe
        : null;
  const latestQuarterlyPe =
    historicalPoints.length > 0
      ? historicalPoints[historicalPoints.length - 1].rawPe
      : null;

  const series: PeDataPoint[] = [...historicalPoints];
  if (shouldAppendLivePoint(liveCandidatePe, latestQuarterlyPe)) {
    const impliedPrice = isPositive(cleanLivePrice)
      ? cleanLivePrice
      : isPositive(latestEpsTtm)
        ? liveCandidatePe * latestEpsTtm
        : null;

    series.push({
      label: 'Live',
      fy: latestQ?.fy ?? '',
      quarter: latestQ?.quarter ?? 0,
      rawPe: liveCandidatePe,
      chartPe: Math.min(liveCandidatePe, outlierCap),
      epsTtm: latestEpsTtm,
      pbRatio: latestPbRatio,
      impliedPrice,
      isLoss: false,
      isOutlier: liveCandidatePe > outlierCap,
      isLive: true,
    });
  }

  // Historical distribution stats strictly exclude any appended 'Live' point
  const medianPe = computeQuantile(positiveHistoricalPes, 0.5);
  const p25Pe = computeQuantile(positiveHistoricalPes, 0.25);
  const p75Pe = computeQuantile(positiveHistoricalPes, 0.75);
  const minPe = positiveHistoricalPes.length > 0 ? positiveHistoricalPes[0] : null;
  const maxPe =
    positiveHistoricalPes.length > 0
      ? positiveHistoricalPes[positiveHistoricalPes.length - 1]
      : null;

  const totalQuarters = sortedQuarters.length;
  const validPositiveCount = positiveHistoricalPes.length;
  const lossQuarterCount = historicalPoints.filter((p) => p.isLoss).length;
  const extremeOutlierCount = positiveHistoricalPes.filter(
    (pe) => pe > outlierCap
  ).length;

  const epsGrowthYoY = resolveEpsGrowthYoY(sortedQuarters, latestQ);
  const pegRatio =
    isPositive(currentPe) && isPositive(epsGrowthYoY)
      ? currentPe / epsGrowthYoY
      : null;
  const earningsYieldPct = isPositive(currentPe) ? (1 / currentPe) * 100 : null;

  const sectorMedianPe = finiteOrNull(valuationContext?.sector_median_pe);
  const discountToMedianPct = computeDiscountPct(currentPe, medianPe);
  const discountToSectorPct = computeDiscountPct(currentPe, sectorMedianPe);

  const effectiveSector = sector ?? valuationContext?.sector ?? latestQ?.sector ?? null;
  const isBfiOrInsurance = isBfiOrInsuranceSector(effectiveSector);

  const { verdict, verdictLabel, headline, rationale } = buildVerdict({
    currentPe,
    medianPe,
    validPositiveCount,
    epsGrowthYoY,
    pegRatio,
    latestRoeTtm,
    discountToMedianPct,
    discountToSectorPct,
    sectorMedianPe,
  });

  const warnings = buildWarnings({
    totalQuarters,
    validPositiveCount,
    lossQuarterCount,
    extremeOutlierCount,
    outlierCap,
    isBfiOrInsurance,
    latestPbRatio,
    latestRoeTtm,
    valuationContext,
  });

  return {
    series,
    currentPe,
    currentPeSource,
    latestEpsTtm,
    latestBvps,
    latestRoeTtm,
    latestPbRatio,
    epsGrowthYoY,
    pegRatio,
    earningsYieldPct,
    medianPe,
    p25Pe,
    p75Pe,
    minPe,
    maxPe,
    totalQuarters,
    validPositiveCount,
    lossQuarterCount,
    extremeOutlierCount,
    discountToMedianPct,
    discountToSectorPct,
    verdict,
    verdictLabel,
    headline,
    rationale,
    isBfiOrInsurance,
    warnings,
  };
}
