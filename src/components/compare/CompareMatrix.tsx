import { useMemo, useState } from 'react';
import { AlertTriangle, Check, EyeOff, Eye, Trophy } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Explain } from '@/components/Explain';
import type { GlossaryKey } from '@/lib/glossary';
import { useT } from '@/i18n';
import { fmtMoney, fmtMoneyCompact, fmtPercent } from '@/i18n/format';
import { getSectorGroup } from '@/lib/quarterlyRowOrder';
import { cn } from '@/lib/utils';
import type { QuarterRecord } from '@/types/quarterly';
import {
  COMPARE_SERIES_COLORS,
  getSectorStyle,
  type ComparedStock,
  type SectorBenchmarkValue,
  type SectorBenchmarks,
} from './CompareControls';

type CategoryId =
  | 'all'
  | 'valuation'
  | 'profitability'
  | 'liquidity'
  | 'solvency'
  | 'efficiency'
  | 'dividends';

type WinnerRule = 'max' | 'maxPositive' | 'minPositive' | 'minNonNegative' | 'none';
type ValueKind = 'multiple' | 'percent' | 'money' | 'moneyCompact' | 'ratioX' | 'days' | 'custom';

interface MetricCell {
  num: number | null;
  display: string;
  sub?: string;
  isNegativeCritical?: boolean;
}

interface MetricRowDef {
  id: string;
  category: Exclude<CategoryId, 'all'>;
  labelKey: string;
  benchmarkKey?: string;
  kind: ValueKind;
  winner: WinnerRule;
  /** Marks valuation multiples where negative values signify losses/insolvency and should warn. */
  negativeIsCritical?: boolean;
  /** Restrict row to specific normalized sector groups unless any stock has a non-null value. */
  sectorOnly?: ('bfi' | 'insurance')[];
  term?: GlossaryKey;
  defKey?: string;
  getCell: (stock: ComparedStock, latestQ: QuarterRecord | undefined) => MetricCell;
}

const BFI_GROUPS = new Set(['bank', 'development_bank', 'finance', 'microfinance']);
const INS_GROUPS = new Set(['insurance', 'life_insurance', 'non_life_insurance']);

const readComputed = (q: QuarterRecord | undefined, key: string): number | null => {
  if (!q?.computed) return null;
  const map = q.computed as unknown as Record<string, number | null | undefined>;
  const v = map[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
};

const readRaw = (q: QuarterRecord | undefined, keys: string[]): number | null => {
  if (!q?.raw) return null;
  for (const k of keys) {
    const exact = q.raw[k];
    if (typeof exact === 'number' && Number.isFinite(exact)) return exact;
    const target = k.toLowerCase().replace(/\s+/g, '');
    const found = Object.keys(q.raw).find((rk) => rk.toLowerCase().replace(/\s+/g, '') === target);
    if (found) {
      const val = q.raw[found];
      if (typeof val === 'number' && Number.isFinite(val)) return val;
    }
  }
  return null;
};

const numCell = (
  v: number | null,
  kind: ValueKind,
  opts?: { negativeIsCritical?: boolean; sub?: string },
): MetricCell => {
  if (v === null || v === undefined || !Number.isFinite(v)) {
    return { num: null, display: '-' };
  }
  const neg = !!opts?.negativeIsCritical && v < 0;
  let display = '-';
  if (kind === 'multiple') {
    display = v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  } else if (kind === 'ratioX') {
    display = `${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}x`;
  } else if (kind === 'percent') {
    display = fmtPercent(v, 2, false);
  } else if (kind === 'money') {
    display = fmtMoney(v, true);
  } else if (kind === 'moneyCompact') {
    display = fmtMoneyCompact(v);
  } else if (kind === 'days') {
    display = `${v.toFixed(1)} d`;
  }
  return { num: v, display, sub: opts?.sub, isNegativeCritical: neg };
};

const formatBenchmark = (v: number | null | undefined, kind: ValueKind): string => {
  if (v === null || v === undefined || !Number.isFinite(v)) return '-';
  if (kind === 'custom') return fmtPercent(v, 2, false);
  return numCell(v, kind).display;
};

const getCurrentRatio = (q: QuarterRecord | undefined): number | null => {
  const fromComputed = readComputed(q, 'current_ratio');
  if (fromComputed !== null) return fromComputed;
  const ca = readRaw(q, ['Current Assets', 'current_assets']);
  const cl = readRaw(q, ['Current Liabilities', 'current_liabilities']);
  if (ca !== null && cl !== null && cl > 0) return +(ca / cl).toFixed(2);
  return null;
};

const getWorkingCapital = (q: QuarterRecord | undefined): number | null => {
  const fromComputed = readComputed(q, 'working_capital');
  if (fromComputed !== null) return fromComputed;
  const ca = readRaw(q, ['Current Assets', 'current_assets']);
  const cl = readRaw(q, ['Current Liabilities', 'current_liabilities']);
  if (ca !== null && cl !== null) return ca - cl;
  return null;
};

const getEquityToAssets = (q: QuarterRecord | undefined): number | null => {
  const fromComputed = readComputed(q, 'equity_to_assets');
  if (fromComputed !== null) return fromComputed;
  const eq = readRaw(q, ['Total Equity', 'total_equity']);
  const ta = readRaw(q, ['Total Assets', 'total_assets']);
  if (eq !== null && ta !== null && ta > 0) return +((eq / ta) * 100).toFixed(2);
  return null;
};

const getLatestDividendCell = (
  stock: ComparedStock,
  t: (k: string, vars?: Record<string, string | number>) => string,
): MetricCell => {
  if (!stock.dividends || stock.dividends.length === 0) {
    return { num: null, display: '-' };
  }
  const sorted = [...stock.dividends].sort((a, b) => b.fiscalYear.localeCompare(a.fiscalYear));
  const latest = sorted[0];
  if (!latest) return { num: null, display: '-' };
  const total = Number(latest.totalPercent) || 0;
  const bonus = Number(latest.bonusPercent) || 0;
  const cash = Number(latest.cashPercent) || 0;
  return {
    num: total,
    display: fmtPercent(total, 2, false),
    sub: t('compare.divBreakdown', {
      fy: latest.fiscalYear,
      bonus: bonus.toFixed(1),
      cash: cash.toFixed(1),
    }),
  };
};

const pickWinnerIndices = (cells: MetricCell[], rule: WinnerRule): Set<number> => {
  const winners = new Set<number>();
  if (rule === 'none') return winners;

  const valid = cells
    .map((c, idx) => ({ idx, val: c.num }))
    .filter((x): x is { idx: number; val: number } => x.val !== null && Number.isFinite(x.val));

  if (valid.length < 2) return winners;

  let candidates = valid;
  if (rule === 'maxPositive' || rule === 'minPositive') {
    candidates = valid.filter((x) => x.val > 0);
  } else if (rule === 'minNonNegative') {
    candidates = valid.filter((x) => x.val >= 0);
  }

  if (candidates.length === 0) return winners;

  const targetVal =
    rule === 'max' || rule === 'maxPositive'
      ? Math.max(...candidates.map((c) => c.val))
      : Math.min(...candidates.map((c) => c.val));

  for (const c of candidates) {
    if (Math.abs(c.val - targetVal) < 1e-6) winners.add(c.idx);
  }
  return winners;
};

interface CompareMatrixProps {
  stocks: ComparedStock[];
  benchmarks: SectorBenchmarks | null;
  benchmarkSector: string;
  primarySymbol: string;
  mixedSectors: boolean;
}

export const CompareMatrix = ({
  stocks,
  benchmarks,
  benchmarkSector,
  primarySymbol,
  mixedSectors,
}: CompareMatrixProps) => {
  const { t } = useT();
  const [activeCategory, setActiveCategory] = useState<CategoryId>('all');
  const [hideEmptyRows, setHideEmptyRows] = useState(true);

  const rows: MetricRowDef[] = useMemo(
    () => [
      // 1. Valuation
      {
        id: 'pe',
        category: 'valuation',
        labelKey: 'm_pe',
        benchmarkKey: 'pe_ratio',
        kind: 'multiple',
        winner: 'minPositive',
        negativeIsCritical: true,
        term: 'pe',
        getCell: (s, q) => {
          const eps = readComputed(q, 'eps_ttm');
          const ltp = s.meta?.ltp ?? null;
          const livePe = ltp && ltp > 0 && eps != null && eps !== 0 ? +(ltp / eps).toFixed(2) : null;
          return numCell(livePe ?? readComputed(q, 'pe_ratio'), 'multiple', {
            negativeIsCritical: true,
          });
        },
      },
      {
        id: 'pb',
        category: 'valuation',
        labelKey: 'm_pb',
        benchmarkKey: 'pb_ratio',
        kind: 'multiple',
        winner: 'minPositive',
        negativeIsCritical: true,
        term: 'pb',
        getCell: (s, q) => {
          const bvps = readComputed(q, 'bvps');
          const ltp = s.meta?.ltp ?? null;
          const livePb = ltp && ltp > 0 && bvps != null && bvps !== 0 ? +(ltp / bvps).toFixed(2) : null;
          return numCell(livePb ?? readComputed(q, 'pb_ratio'), 'multiple', {
            negativeIsCritical: true,
          });
        },
      },
      {
        id: 'ps',
        category: 'valuation',
        labelKey: 'm_ps',
        benchmarkKey: 'ps_ratio',
        kind: 'multiple',
        winner: 'minPositive',
        negativeIsCritical: true,
        defKey: 'quarterly.def_ps',
        getCell: (s, q) => {
          const rps = readComputed(q, 'revenue_per_share');
          const ltp = s.meta?.ltp ?? null;
          const livePs = ltp && ltp > 0 && rps != null && rps > 0 ? +(ltp / rps).toFixed(2) : null;
          return numCell(livePs ?? readComputed(q, 'ps_ratio'), 'multiple', {
            negativeIsCritical: true,
          });
        },
      },
      {
        id: 'graham',
        category: 'valuation',
        labelKey: 'm_graham',
        benchmarkKey: 'graham_number',
        kind: 'money',
        winner: 'none',
        defKey: 'quarterly.def_graham',
        getCell: (s, q) => {
          const g = readComputed(q, 'graham_number');
          const ltp = s.meta?.ltp ?? null;
          const sub =
            g != null && ltp != null && ltp > 0
              ? `${((g / ltp - 1) * 100) >= 0 ? '+' : ''}${((g / ltp - 1) * 100).toFixed(1)}% vs LTP`
              : undefined;
          return numCell(g, 'money', { sub });
        },
      },
      {
        id: 'peg',
        category: 'valuation',
        labelKey: 'm_peg',
        benchmarkKey: 'peg_ratio',
        kind: 'multiple',
        winner: 'minPositive',
        negativeIsCritical: true,
        defKey: 'quarterly.def_peg',
        getCell: (_s, q) =>
          numCell(readComputed(q, 'peg_ratio'), 'multiple', { negativeIsCritical: true }),
      },
      {
        id: 'earningsYield',
        category: 'valuation',
        labelKey: 'm_earningsYield',
        benchmarkKey: 'earnings_yield',
        kind: 'percent',
        winner: 'maxPositive',
        defKey: 'quarterly.def_earningsYield',
        getCell: (s, q) => {
          const eps = readComputed(q, 'eps_ttm');
          const ltp = s.meta?.ltp ?? null;
          const liveEy =
            ltp && ltp > 0 && eps != null ? +((eps / ltp) * 100).toFixed(2) : null;
          return numCell(liveEy ?? readComputed(q, 'earnings_yield'), 'percent');
        },
      },

      // 2. Profitability & Returns
      {
        id: 'roe',
        category: 'profitability',
        labelKey: 'm_roe',
        benchmarkKey: 'roe_ttm',
        kind: 'percent',
        winner: 'max',
        term: 'roe',
        getCell: (_s, q) => numCell(readComputed(q, 'roe_ttm'), 'percent'),
      },
      {
        id: 'roa',
        category: 'profitability',
        labelKey: 'm_roa',
        benchmarkKey: 'roa_ttm',
        kind: 'percent',
        winner: 'max',
        defKey: 'quarterly.def_roa',
        getCell: (_s, q) => numCell(readComputed(q, 'roa_ttm'), 'percent'),
      },
      {
        id: 'netMargin',
        category: 'profitability',
        labelKey: 'm_netMargin',
        benchmarkKey: 'net_margin',
        kind: 'percent',
        winner: 'max',
        defKey: 'quarterly.def_netMargin',
        getCell: (_s, q) => numCell(readComputed(q, 'net_margin'), 'percent'),
      },
      {
        id: 'opMargin',
        category: 'profitability',
        labelKey: 'm_opMargin',
        benchmarkKey: 'operating_profit_margin',
        kind: 'percent',
        winner: 'max',
        defKey: 'quarterly.def_opMargin',
        getCell: (_s, q) => numCell(readComputed(q, 'operating_profit_margin'), 'percent'),
      },
      {
        id: 'revTtm',
        category: 'profitability',
        labelKey: 'm_revTtm',
        benchmarkKey: 'revenue_ttm',
        kind: 'moneyCompact',
        winner: 'max',
        defKey: 'quarterly.def_revTtm',
        getCell: (_s, q) => numCell(readComputed(q, 'revenue_ttm'), 'moneyCompact'),
      },
      {
        id: 'npTtm',
        category: 'profitability',
        labelKey: 'm_npTtm',
        benchmarkKey: 'net_profit_ttm',
        kind: 'moneyCompact',
        winner: 'max',
        defKey: 'quarterly.def_npTtm',
        getCell: (_s, q) => numCell(readComputed(q, 'net_profit_ttm'), 'moneyCompact'),
      },
      {
        id: 'epsTtm',
        category: 'profitability',
        labelKey: 'm_epsTtm',
        benchmarkKey: 'eps_ttm',
        kind: 'money',
        winner: 'max',
        term: 'ttmEps',
        getCell: (_s, q) => numCell(readComputed(q, 'eps_ttm'), 'money'),
      },
      {
        id: 'bvps',
        category: 'profitability',
        labelKey: 'm_bvps',
        benchmarkKey: 'bvps',
        kind: 'money',
        winner: 'max',
        term: 'bookValue',
        getCell: (_s, q) => numCell(readComputed(q, 'bvps'), 'money'),
      },

      // 3. Liquidity & Working Capital
      {
        id: 'currentRatio',
        category: 'liquidity',
        labelKey: 'm_currentRatio',
        benchmarkKey: 'current_ratio',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'compare.def_currentRatio',
        getCell: (_s, q) => numCell(getCurrentRatio(q), 'ratioX'),
      },
      {
        id: 'workingCapital',
        category: 'liquidity',
        labelKey: 'm_workingCapital',
        benchmarkKey: 'working_capital',
        kind: 'moneyCompact',
        winner: 'max',
        defKey: 'compare.def_workingCapital',
        getCell: (_s, q) => numCell(getWorkingCapital(q), 'moneyCompact'),
      },
      {
        id: 'wcTurnover',
        category: 'liquidity',
        labelKey: 'm_wcTurnover',
        benchmarkKey: 'working_capital_turnover',
        kind: 'multiple',
        winner: 'maxPositive',
        defKey: 'compare.def_wcTurnover',
        getCell: (_s, q) => numCell(readComputed(q, 'working_capital_turnover'), 'multiple'),
      },

      // 4. Solvency & Leverage
      {
        id: 'de',
        category: 'solvency',
        labelKey: 'm_de',
        benchmarkKey: 'debt_to_equity',
        kind: 'multiple',
        winner: 'minNonNegative',
        defKey: 'quarterly.def_de',
        getCell: (_s, q) => numCell(readComputed(q, 'debt_to_equity'), 'multiple'),
      },
      {
        id: 'intCov',
        category: 'solvency',
        labelKey: 'm_intCov',
        benchmarkKey: 'interest_coverage',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'quarterly.def_intCov',
        getCell: (_s, q) => numCell(readComputed(q, 'interest_coverage'), 'ratioX'),
      },
      {
        id: 'solvencyRatio',
        category: 'solvency',
        labelKey: 'm_solvency',
        benchmarkKey: 'solvency_ratio',
        kind: 'percent',
        winner: 'max',
        defKey: 'compare.def_solvency',
        getCell: (_s, q) => numCell(readComputed(q, 'solvency_ratio'), 'percent'),
      },
      {
        id: 'equityToAssets',
        category: 'solvency',
        labelKey: 'm_equityToAssets',
        benchmarkKey: 'equity_to_assets',
        kind: 'percent',
        winner: 'max',
        defKey: 'compare.def_equityToAssets',
        getCell: (_s, q) => numCell(getEquityToAssets(q), 'percent'),
      },
      {
        id: 'assetCoverage',
        category: 'solvency',
        labelKey: 'm_assetCoverage',
        benchmarkKey: 'asset_coverage',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'compare.def_assetCoverage',
        getCell: (_s, q) => numCell(readComputed(q, 'asset_coverage'), 'ratioX'),
      },
      {
        id: 'car',
        category: 'solvency',
        labelKey: 'm_car',
        benchmarkKey: 'CAR',
        kind: 'percent',
        winner: 'max',
        sectorOnly: ['bfi'],
        term: 'car',
        getCell: (_s, q) => numCell(readRaw(q, ['CAR', 'car']) ?? readComputed(q, 'car'), 'percent'),
      },
      {
        id: 'npl',
        category: 'solvency',
        labelKey: 'm_npl',
        benchmarkKey: 'NPL',
        kind: 'percent',
        winner: 'minNonNegative',
        sectorOnly: ['bfi'],
        term: 'npl',
        getCell: (_s, q) => numCell(readRaw(q, ['NPL', 'npl']) ?? readComputed(q, 'npl'), 'percent'),
      },
      {
        id: 'nim',
        category: 'solvency',
        labelKey: 'm_nim',
        benchmarkKey: 'net_interest_margin',
        kind: 'percent',
        winner: 'max',
        sectorOnly: ['bfi'],
        defKey: 'quarterly.def_nim',
        getCell: (_s, q) => numCell(readComputed(q, 'net_interest_margin'), 'percent'),
      },
      {
        id: 'costOfFunds',
        category: 'solvency',
        labelKey: 'm_costOfFunds',
        benchmarkKey: 'Cost of funds',
        kind: 'percent',
        winner: 'minNonNegative',
        sectorOnly: ['bfi'],
        defKey: 'compare.def_costOfFunds',
        getCell: (_s, q) =>
          numCell(readRaw(q, ['Cost of funds', 'Cost of Funds', 'cost_of_funds']), 'percent'),
      },
      {
        id: 'combinedRatio',
        category: 'solvency',
        labelKey: 'm_combined',
        benchmarkKey: 'combined_ratio',
        kind: 'percent',
        winner: 'minPositive',
        sectorOnly: ['insurance'],
        defKey: 'quarterly.def_combined',
        getCell: (_s, q) => numCell(readComputed(q, 'combined_ratio'), 'percent'),
      },
      {
        id: 'invYield',
        category: 'solvency',
        labelKey: 'm_invYield',
        benchmarkKey: 'investment_yield',
        kind: 'percent',
        winner: 'max',
        sectorOnly: ['insurance'],
        defKey: 'quarterly.def_invYield',
        getCell: (_s, q) => numCell(readComputed(q, 'investment_yield'), 'percent'),
      },

      // 5. Efficiency & Cash Flow
      {
        id: 'assetTurnover',
        category: 'efficiency',
        labelKey: 'm_assetTurnover',
        benchmarkKey: 'asset_turnover',
        kind: 'percent',
        winner: 'max',
        defKey: 'quarterly.def_assetTurnover',
        getCell: (_s, q) => numCell(readComputed(q, 'asset_turnover'), 'percent'),
      },
      {
        id: 'fixedAsset',
        category: 'efficiency',
        labelKey: 'm_fixedAsset',
        benchmarkKey: 'fixed_asset_turnover',
        kind: 'multiple',
        winner: 'max',
        defKey: 'quarterly.def_fixedAsset',
        getCell: (_s, q) => numCell(readComputed(q, 'fixed_asset_turnover'), 'multiple'),
      },
      {
        id: 'opexRatio',
        category: 'efficiency',
        labelKey: 'm_opexRatio',
        benchmarkKey: 'operating_expense_ratio',
        kind: 'percent',
        winner: 'minNonNegative',
        defKey: 'compare.def_opexRatio',
        getCell: (_s, q) => numCell(readComputed(q, 'operating_expense_ratio'), 'percent'),
      },
      {
        id: 'dso',
        category: 'efficiency',
        labelKey: 'm_dso',
        benchmarkKey: 'dso',
        kind: 'days',
        winner: 'minNonNegative',
        defKey: 'compare.def_dso',
        getCell: (_s, q) => numCell(readComputed(q, 'dso'), 'days'),
      },
      {
        id: 'ebitdaTtm',
        category: 'efficiency',
        labelKey: 'm_ebitdaTtm',
        benchmarkKey: 'ebitda_ttm',
        kind: 'moneyCompact',
        winner: 'max',
        defKey: 'compare.def_ebitdaTtm',
        getCell: (_s, q) => numCell(readComputed(q, 'ebitda_ttm'), 'moneyCompact'),
      },
      {
        id: 'cashFlowRatio',
        category: 'efficiency',
        labelKey: 'm_cashFlowRatio',
        benchmarkKey: 'cash_flow_ratio',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'compare.def_cashFlowRatio',
        getCell: (_s, q) => numCell(readComputed(q, 'cash_flow_ratio'), 'ratioX'),
      },
      {
        id: 'cfoEbitda',
        category: 'efficiency',
        labelKey: 'm_cfoEbitda',
        benchmarkKey: 'cfo_to_ebitda',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'compare.def_cfoEbitda',
        getCell: (_s, q) => numCell(readComputed(q, 'cfo_to_ebitda'), 'ratioX'),
      },
      {
        id: 'cfoNetProfit',
        category: 'efficiency',
        labelKey: 'm_cfoNetProfit',
        benchmarkKey: 'cfo_to_net_profit',
        kind: 'ratioX',
        winner: 'max',
        defKey: 'compare.def_cfoNetProfit',
        getCell: (_s, q) => numCell(readComputed(q, 'cfo_to_net_profit'), 'ratioX'),
      },
      {
        id: 'cfoRevenue',
        category: 'efficiency',
        labelKey: 'm_cfoRevenue',
        benchmarkKey: 'cfo_to_revenue',
        kind: 'percent',
        winner: 'max',
        defKey: 'compare.def_cfoRevenue',
        getCell: (_s, q) => numCell(readComputed(q, 'cfo_to_revenue'), 'percent'),
      },

      // 6. Dividends & Ownership
      {
        id: 'latestDividend',
        category: 'dividends',
        labelKey: 'm_latestDividend',
        benchmarkKey: 'dividend_yield',
        kind: 'custom',
        winner: 'max',
        term: 'cashDividend',
        getCell: (s) => getLatestDividendCell(s, t),
      },
      {
        id: 'marketCap',
        category: 'dividends',
        labelKey: 'm_marketCap',
        kind: 'moneyCompact',
        winner: 'none',
        term: 'marketCap',
        getCell: (s, q) => {
          let mc = s.meta?.marketCap ?? null;
          if ((mc == null || mc <= 0) && s.meta?.ltp && s.meta.ltp > 0) {
            const shares =
              s.meta.sharesOutstanding ??
              readRaw(q, ['Number of Shares', 'number_of_shares']);
            if (shares && shares > 0) mc = s.meta.ltp * shares;
          }
          return numCell(mc, 'moneyCompact');
        },
      },
      {
        id: 'paidUp',
        category: 'dividends',
        labelKey: 'm_paidUp',
        kind: 'moneyCompact',
        winner: 'none',
        term: 'paidUpCapital',
        getCell: (s, q) =>
          numCell(
            readRaw(q, ['Paid Up Capital', 'paid_up_capital']) ?? s.meta?.paidUpCapital ?? null,
            'moneyCompact',
          ),
      },
      {
        id: 'ownership',
        category: 'dividends',
        labelKey: 'm_ownership',
        kind: 'custom',
        winner: 'none',
        defKey: 'compare.def_ownership',
        getCell: (s) => {
          const pro = s.meta?.promoterHolding ?? null;
          const pub = s.meta?.publicHolding ?? null;
          if (pro == null && pub == null) return { num: null, display: '-' };
          return {
            num: pro,
            display: `${pro != null ? pro.toFixed(1) : '-'}% / ${pub != null ? pub.toFixed(1) : '-'}%`,
          };
        },
      },
    ],
    [t],
  );

  const stockSectorFlags = useMemo(() => {
    let hasBfi = false;
    let hasIns = false;
    for (const s of stocks) {
      const grp = getSectorGroup(s.quarterly?.sector || s.meta?.sector || '');
      if (BFI_GROUPS.has(grp)) hasBfi = true;
      if (INS_GROUPS.has(grp)) hasIns = true;
    }
    return { hasBfi, hasIns };
  }, [stocks]);

  const evaluatedRows = useMemo(() => {
    return rows.map((row) => {
      const cells = stocks.map((s) => {
        const qs = s.quarterly?.quarters ?? [];
        const latestQ = qs[qs.length - 1];
        return row.getCell(s, latestQ);
      });
      const bench = row.benchmarkKey ? benchmarks?.metrics?.[row.benchmarkKey] : undefined;
      const winners = pickWinnerIndices(cells, row.winner);
      const anyStockValue = cells.some((c) => c.num !== null || c.display !== '-');
      const sectorAllowed =
        !row.sectorOnly ||
        (row.sectorOnly.includes('bfi') && stockSectorFlags.hasBfi) ||
        (row.sectorOnly.includes('insurance') && stockSectorFlags.hasIns) ||
        anyStockValue;

      return { row, cells, bench, winners, anyStockValue, sectorAllowed };
    });
  }, [rows, stocks, benchmarks, stockSectorFlags]);

  const winTotals = useMemo(() => {
    const counts = stocks.map(() => 0);
    for (const er of evaluatedRows) {
      if (!er.sectorAllowed) continue;
      er.winners.forEach((idx) => {
        if (idx < counts.length) counts[idx] += 1;
      });
    }
    return counts;
  }, [evaluatedRows, stocks]);

  const CATEGORIES: { id: CategoryId; labelKey: string }[] = [
    { id: 'all', labelKey: 'compare.catAll' },
    { id: 'valuation', labelKey: 'compare.catValuation' },
    { id: 'profitability', labelKey: 'compare.catProfitability' },
    { id: 'liquidity', labelKey: 'compare.catLiquidity' },
    { id: 'solvency', labelKey: 'compare.catSolvency' },
    { id: 'efficiency', labelKey: 'compare.catEfficiency' },
    { id: 'dividends', labelKey: 'compare.catDividends' },
  ];

  const visibleRows = useMemo(() => {
    return evaluatedRows.filter((er) => {
      if (!er.sectorAllowed) return false;
      if (activeCategory !== 'all' && er.row.category !== activeCategory) return false;
      if (hideEmptyRows && !er.anyStockValue) return false;
      return true;
    });
  }, [evaluatedRows, activeCategory, hideEmptyRows]);

  const groupedSections = useMemo(() => {
    const order: Exclude<CategoryId, 'all'>[] = [
      'valuation',
      'profitability',
      'liquidity',
      'solvency',
      'efficiency',
      'dividends',
    ];
    return order
      .map((cat) => ({
        category: cat,
        labelKey: `compare.cat${cat.charAt(0).toUpperCase()}${cat.slice(1)}`,
        items: visibleRows.filter((r) => r.row.category === cat),
      }))
      .filter((g) => g.items.length > 0);
  }, [visibleRows]);

  const sectorLabel = benchmarkSector ? getSectorStyle(benchmarkSector, t).label : '';

  return (
    <section className="surface p-4 sm:p-5 space-y-4">
      {/* Header + Winner Tally */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <h2 className="text-base font-semibold text-foreground sm:text-lg">
            {t('compare.matrixTitle')}
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground leading-relaxed">
            {t('compare.matrixSubtitle')}
          </p>
          {sectorLabel && (
            <p className="mt-1 text-xs text-muted-foreground">
              {mixedSectors
                ? t('compare.benchmarksNoteMixed', { symbol: primarySymbol, sector: sectorLabel })
                : t('compare.benchmarksNoteSame', { sector: sectorLabel })}
            </p>
          )}
        </div>

        {/* Scorecard summary */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground">
            <Trophy className="h-3.5 w-3.5 text-warning" aria-hidden="true" />
            {t('compare.winnerSummary')}:
          </span>
          {stocks.map((s, idx) => (
            <Badge
              key={s.symbol}
              variant="outline"
              className="gap-1.5 font-mono text-xs"
            >
              <span
                aria-hidden="true"
                className="h-2 w-2 rounded-full"
                style={{ background: COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length] }}
              />
              <span>{s.symbol}</span>
              <span className="text-success font-semibold">
                {t('compare.winsCount', { n: winTotals[idx] ?? 0 })}
              </span>
            </Badge>
          ))}
        </div>
      </div>

      {/* Category Filter Pills & Empty-Row Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-y border-border py-3">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label={t('compare.matrixTitle')}>
          {CATEGORIES.map((cat) => {
            const active = activeCategory === cat.id;
            return (
              <button
                key={cat.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveCategory(cat.id)}
                className={cn(
                  'rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                  active
                    ? 'border-primary bg-primary text-primary-foreground'
                    : 'border-border bg-background text-muted-foreground hover:border-primary/40 hover:text-foreground',
                )}
              >
                {t(cat.labelKey)}
              </button>
            );
          })}
        </div>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setHideEmptyRows((v) => !v)}
          className="h-8 gap-1.5 text-xs text-muted-foreground"
        >
          {hideEmptyRows ? (
            <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <Eye className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {t('compare.showDifferencesOnly')}
        </Button>
      </div>

      {/* Desktop Matrix Table */}
      <div className="hidden md:block overflow-x-auto rounded-lg border border-border">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="border-b border-border bg-muted/40">
              <th className="sticky left-0 z-10 min-w-[220px] bg-muted/95 px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {t('compare.colMetric')}
              </th>
              {stocks.map((s, idx) => (
                <th
                  key={s.symbol}
                  className="min-w-[130px] px-3 py-3 text-right font-mono text-xs font-semibold text-foreground"
                >
                  <span className="inline-flex items-center justify-end gap-1.5">
                    <span
                      aria-hidden="true"
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ background: COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length] }}
                    />
                    {s.symbol}
                  </span>
                </th>
              ))}
              <th className="min-w-[125px] border-l border-border bg-muted/50 px-3 py-3 text-right text-xs font-semibold text-muted-foreground">
                {t('compare.colSectorMedian')}
              </th>
              <th className="min-w-[125px] bg-muted/50 px-3 py-3 text-right text-xs font-semibold text-muted-foreground">
                {t('compare.colSectorBest')}
              </th>
            </tr>
          </thead>
          <tbody>
            {groupedSections.map((group) => (
              <SectionGroupDesktop
                key={group.category}
                group={group}
                stockCount={stocks.length}
                t={t}
              />
            ))}
          </tbody>
        </table>
      </div>

      {/* Mobile Stacked Comparison Cards */}
      <div className="space-y-5 md:hidden">
        {groupedSections.map((group) => (
          <div key={group.category} className="space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              {t(group.labelKey)}
            </h3>
            <div className="space-y-2">
              {group.items.map(({ row, cells, bench, winners }) => (
                <div
                  key={row.id}
                  className="rounded-lg border border-border bg-background p-3 space-y-2"
                >
                  <div className="flex items-center gap-1.5 text-sm font-medium text-foreground">
                    <span>{t(`compare.${row.labelKey}`)}</span>
                    {row.term ? (
                      <Explain term={row.term} />
                    ) : row.defKey ? (
                      <Explain title={t(`compare.${row.labelKey}`)} text={t(row.defKey)} />
                    ) : null}
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    {stocks.map((s, idx) => {
                      const cell = cells[idx];
                      const isWinner = winners.has(idx);
                      const color = COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length];
                      return (
                        <div
                          key={s.symbol}
                          className={cn(
                            'rounded-md border px-2.5 py-1.5',
                            isWinner
                              ? 'border-success/40 bg-success/10'
                              : cell.isNegativeCritical
                                ? 'border-destructive/40 bg-destructive/10'
                                : 'border-border bg-card',
                          )}
                        >
                          <div className="flex items-center justify-between gap-1 text-[11px]">
                            <span className="inline-flex items-center gap-1 font-mono font-semibold text-muted-foreground">
                              <span
                                aria-hidden="true"
                                className="h-2 w-2 rounded-full"
                                style={{ background: color }}
                              />
                              {s.symbol}
                            </span>
                            {isWinner && (
                              <span className="inline-flex items-center gap-0.5 text-success font-medium">
                                <Check className="h-3 w-3" aria-hidden="true" />
                                {t('compare.winnerLabel')}
                              </span>
                            )}
                            {cell.isNegativeCritical && (
                              <span className="inline-flex items-center gap-0.5 text-destructive font-medium">
                                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                              </span>
                            )}
                          </div>
                          <div
                            className={cn(
                              'mt-0.5 font-mono text-sm font-semibold',
                              isWinner
                                ? 'text-success'
                                : cell.isNegativeCritical
                                  ? 'text-destructive'
                                  : 'text-foreground',
                            )}
                          >
                            {cell.display}
                          </div>
                          {cell.sub && (
                            <p className="text-[11px] text-muted-foreground">{cell.sub}</p>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {(bench?.median != null || bench?.best != null) && (
                    <div className="flex items-center justify-between border-t border-border/60 pt-1.5 text-[11px] text-muted-foreground">
                      <span>
                        {t('compare.colSectorMedian')}:{' '}
                        <strong className="font-mono text-foreground">
                          {formatBenchmark(bench?.median, row.kind)}
                        </strong>
                      </span>
                      <span>
                        {t('compare.colSectorBest')}:{' '}
                        <strong className="font-mono text-foreground">
                          {formatBenchmark(bench?.best, row.kind)}
                          {bench?.bestSymbol ? ` (${bench.bestSymbol})` : ''}
                        </strong>
                      </span>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
};

interface EvaluatedRowItem {
  row: MetricRowDef;
  cells: MetricCell[];
  bench: SectorBenchmarkValue | undefined;
  winners: Set<number>;
}

const SectionGroupDesktop = ({
  group,
  stockCount,
  t,
}: {
  group: { category: string; labelKey: string; items: EvaluatedRowItem[] };
  stockCount: number;
  t: (key: string, vars?: Record<string, string | number>) => string;
}) => (
  <>
    <tr className="border-y border-border bg-muted/25">
      <td
        colSpan={stockCount + 3}
        className="px-4 py-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground"
      >
        {t(group.labelKey)}
      </td>
    </tr>
    {group.items.map(({ row, cells, bench, winners }, rowIdx) => (
      <tr
        key={row.id}
        className={cn(
          'border-b border-border/70 transition-colors hover:bg-muted/35',
          rowIdx % 2 === 1 && 'bg-muted/10',
        )}
      >
        <td className="sticky left-0 z-10 bg-card px-4 py-2.5 text-sm font-medium text-foreground">
          <div className="flex items-center gap-1.5">
            <span>{t(`compare.${row.labelKey}`)}</span>
            {row.term ? (
              <Explain term={row.term} />
            ) : row.defKey ? (
              <Explain title={t(`compare.${row.labelKey}`)} text={t(row.defKey)} />
            ) : null}
          </div>
        </td>

        {cells.map((cell, idx) => {
          const isWinner = winners.has(idx);
          return (
            <td key={idx} className="px-3 py-2.5 text-right font-mono align-middle">
              <div className="inline-flex flex-col items-end">
                <span
                  className={cn(
                    'inline-flex items-center gap-1 rounded px-2 py-0.5 text-sm',
                    isWinner && 'bg-success/10 text-success font-semibold',
                    !isWinner && cell.isNegativeCritical && 'bg-destructive/10 text-destructive font-medium',
                    !isWinner && !cell.isNegativeCritical && 'text-foreground',
                  )}
                >
                  {isWinner && <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
                  {!isWinner && cell.isNegativeCritical && (
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  )}
                  <span>{cell.display}</span>
                </span>
                {cell.sub && (
                  <span className="mt-0.5 font-sans text-[11px] text-muted-foreground">
                    {cell.sub}
                  </span>
                )}
              </div>
            </td>
          );
        })}

        <td className="border-l border-border bg-muted/15 px-3 py-2.5 text-right font-mono text-sm text-muted-foreground">
          {formatBenchmark(bench?.median, row.kind)}
        </td>
        <td className="bg-muted/15 px-3 py-2.5 text-right font-mono text-sm text-muted-foreground">
          <div>{formatBenchmark(bench?.best, row.kind)}</div>
          {bench?.bestSymbol && (
            <div className="text-[10px] font-mono text-muted-foreground/80">
              {bench.bestSymbol}
            </div>
          )}
        </td>
      </tr>
    ))}
  </>
);
