// src/components/QuarterlyDataTable.tsx
// Metric table: rows = metrics, columns = quarters (most recent left), with YoY and sector benchmarks.
// Below the md breakpoint each metric becomes a card (latest value large, earlier quarters small).

import { Fragment, useState, useEffect, useMemo, useRef, type CSSProperties } from 'react';
import {
  TrendingUp,
  TrendingDown,
  Minus,
  GripVertical,
  RotateCcw,
  ArrowUpToLine,
  Filter,
  X,
  CheckCircle2,
  AlertTriangle,
  PlusCircle,
} from 'lucide-react';
import {
  DndContext,
  DragOverlay,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragStartEvent,
  type DragEndEvent,
} from '@dnd-kit/core';
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Explain } from '@/components/Explain';
import type { GlossaryKey } from '@/lib/glossary';
import {
  getSectorGroup,
  loadRowOrder,
  saveRowOrder,
  clearRowOrder,
  applyRowOrder,
  mergeVisibleOrder,
  loadRowSelection,
  saveRowSelection,
  clearRowSelection,
  moveSelectedBlock,
  moveSelectedToTop,
} from '@/lib/quarterlyRowOrder';
import { useT } from '@/i18n';
import { fmtMoneyCompact, fmtMoney, fmtPercent } from '@/i18n/format';
import type {
  QuarterRecord,
  MetricBenchmark,
  SectorBenchmarksResponse,
} from '@/types/quarterly';

interface QuarterlyDataTableProps {
  quarters: QuarterRecord[];   // sorted oldest to newest
  mode: 'screen1' | 'screen2'; // which metric set to display
  /** Optional explicit company sector; falls back to quarters[0].sector. */
  sector?: string | null;
  /** Simple view: only the few numbers that matter most for the sector. */
  simple?: boolean;
  /** Called by the "Show all numbers" button in simple view. */
  onShowAll?: () => void;
  /** Sector benchmark statistics for peer comparison. */
  benchmarks?: SectorBenchmarksResponse | null;
  /** Localized sector display label for tooltips/notices. */
  sectorLabel?: string;
  /** Active stock symbol for dynamic tooltip readings. */
  symbol?: string;
  /** Callback to jump to Manage tab to enter missing NFRS figures. */
  onOpenManageNfrs?: () => void;
}

const DASH = '-';

// ── Formatter helpers ─────────────────────────────────────────────────────────
const fmt = (v: number | null | undefined, decimals = 2): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return DASH;
  return v.toLocaleString('en-IN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
};

const fmtPct = (v: number | null | undefined): string => fmtPercent(v, 2, false);

const PCT_KEY_RE = /\b(margin|ratio|roe|roa|npl|car|rate|spread|yield|turnover)\b/i;
const MULTIPLE_KEY_RE = /\b(pe|pb|ps|peg)\s+ratio\b/i;
const COUNT_OR_PER_SHARE_RE = /\b(eps|book value|shares|number of|no of)\b/i;

const smartFormat = (key: string, v: number | null | undefined): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return DASH;
  const lKey = key.toLowerCase();

  if (MULTIPLE_KEY_RE.test(lKey) || lKey.includes('solvency')) {
    return fmt(v);
  }
  if (PCT_KEY_RE.test(lKey) || lKey.includes('cost of funds')) {
    return fmtPercent(v, 2, false);
  }
  if (COUNT_OR_PER_SHARE_RE.test(lKey)) {
    return v.toLocaleString('en-IN', { maximumFractionDigits: 2 });
  }
  return fmtMoneyCompact(v);
};

// ── Year-on-year chip: arrow and sign as well as colour ──────────────────────
const YoYChip = ({ value }: { value: number | null | undefined }) => {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return <span className="text-muted-foreground text-xs">{DASH}</span>;
  }
  if (Math.abs(value) < 0.01) {
    return (
      <span className="inline-flex items-center gap-0.5 text-xs text-muted-foreground font-mono tabular-nums">
        <Minus className="h-3 w-3" aria-hidden="true" />{fmtPercent(value, 2, false)}
      </span>
    );
  }
  const up = value > 0;
  return (
    <span className={`inline-flex items-center gap-0.5 text-xs font-mono tabular-nums ${up ? 'text-success' : 'text-destructive'}`}>
      {up ? <TrendingUp className="h-3 w-3" aria-hidden="true" /> : <TrendingDown className="h-3 w-3" aria-hidden="true" />}
      {fmtPercent(value, 2)}
    </span>
  );
};

type RatioCategory =
  | 'valuation'
  | 'profitability'
  | 'liquidity'
  | 'solvency'
  | 'efficiency'
  | 'cashflow'
  | 'dupont';

type BsSection =
  | 'income'
  | 'assets'
  | 'liabilities'
  | 'equity'
  | 'regulatory'
  | 'perShare';

type BsFilter = 'all' | 'balance_sheet' | 'income' | 'regulatory' | 'per_share';

interface RowDef {
  /** Stable id. Ratio rows use it for the label key (quarterly.row_<id>). */
  id: string;
  /** Canonical persistence key so sector aliases share custom ordering. */
  orderKey?: string;
  /** Resolved label for rows built from published names. */
  label?: string;
  /** Normalized raw ID when mapped in RAW_IDS. */
  rawId?: string;
  getValue: (q: QuarterRecord) => string;
  getNumeric?: (q: QuarterRecord) => number | null | undefined;
  getYoY?: (q: QuarterRecord) => number | null | undefined;
  highlight?: boolean;
  /** Glossary entry to explain this metric */
  term?: GlossaryKey;
  /** True when quarterly.def_<id> holds a short definition */
  hasDef?: boolean;
  /** Category for Ratios tab grouping */
  category?: RatioCategory;
  /** Section for Balance Sheet tab grouping */
  bsSection?: BsSection;
  /** Candidate keys in benchmarks.metrics */
  benchmarkKeys?: string[];
  /** Formatter for benchmark numbers and dynamic tooltip reading */
  formatVal?: (v: number) => string;
  /** True when the metric needs NFRS PDF / note figures when absent */
  nfrsDependent?: boolean;
  /** True when this row is a muted placeholder awaiting NFRS figures */
  isPendingNfrs?: boolean;
}

const raw = (key: string) => (q: QuarterRecord) => smartFormat(key, q.raw?.[key]);
const cr = (v: number | null | undefined) => (v === null || v === undefined || Number.isNaN(v) ? DASH : fmtMoneyCompact(v));
const rs = (v: number | null | undefined) => (v === null || v === undefined || Number.isNaN(v) ? DASH : fmtMoney(v, true));
const pct = (v: number | null | undefined) => (v === null || v === undefined || Number.isNaN(v) ? DASH : fmtPct(v));
const num = (v: number | null | undefined) => (v === null || v === undefined || Number.isNaN(v) ? DASH : fmt(v));
const fmtDays = (v: number | null | undefined, daysLabel: string) =>
  v === null || v === undefined || Number.isNaN(v) ? DASH : `${fmt(v, 0)} ${daysLabel}`;

// ── Ratio rows ────────────────────────────────────────────────────────────────
const SCREEN1_ROWS: RowDef[] = [
  // Valuation
  {
    id: 'pe', category: 'valuation', term: 'pe',
    benchmarkKeys: ['pe_ratio'],
    getNumeric: q => q.computed.pe_ratio,
    getValue: q => fmt(q.computed.pe_ratio),
    formatVal: v => fmt(v),
  },
  {
    id: 'pb', category: 'valuation', term: 'pb',
    benchmarkKeys: ['pb_ratio'],
    getNumeric: q => q.computed.pb_ratio,
    getValue: q => fmt(q.computed.pb_ratio),
    formatVal: v => fmt(v),
  },
  {
    id: 'ps', category: 'valuation', hasDef: true,
    benchmarkKeys: ['ps_ratio'],
    getNumeric: q => q.computed.ps_ratio,
    getValue: q => fmt(q.computed.ps_ratio),
    formatVal: v => fmt(v),
  },
  {
    id: 'graham', category: 'valuation', hasDef: true,
    benchmarkKeys: ['graham_number'],
    getNumeric: q => q.computed.graham_number,
    getValue: q => rs(q.computed.graham_number),
    formatVal: v => fmtMoney(v, true),
  },
  {
    id: 'earningsYield', category: 'valuation', hasDef: true,
    benchmarkKeys: ['earnings_yield'],
    getNumeric: q => q.computed.earnings_yield,
    getValue: q => pct(q.computed.earnings_yield),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'peg', category: 'valuation', hasDef: true,
    benchmarkKeys: ['peg_ratio'],
    getNumeric: q => q.computed.peg_ratio,
    getValue: q => fmt(q.computed.peg_ratio),
    formatVal: v => fmt(v),
  },

  // Profitability
  {
    id: 'roe', category: 'profitability', term: 'roe',
    benchmarkKeys: ['roe_ttm'],
    getNumeric: q => q.computed.roe_ttm,
    getValue: q => fmtPct(q.computed.roe_ttm),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'roa', category: 'profitability', hasDef: true,
    benchmarkKeys: ['roa_ttm'],
    getNumeric: q => q.computed.roa_ttm,
    getValue: q => fmtPct(q.computed.roa_ttm),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'netMargin', category: 'profitability', hasDef: true,
    benchmarkKeys: ['net_margin'],
    getNumeric: q => q.computed.net_margin,
    getValue: q => fmtPct(q.computed.net_margin),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'opMargin', category: 'profitability', hasDef: true,
    benchmarkKeys: ['operating_profit_margin'],
    getNumeric: q => q.computed.operating_profit_margin,
    getValue: q => pct(q.computed.operating_profit_margin),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'eps', category: 'profitability', highlight: true, term: 'ttmEps',
    benchmarkKeys: ['eps_ttm'],
    getNumeric: q => q.computed.eps_ttm,
    getValue: q => (q.computed.eps_ttm == null ? DASH : fmtMoney(q.computed.eps_ttm, true)),
    getYoY: q => q.yoy.eps_ttm,
    formatVal: v => fmtMoney(v, true),
  },
  {
    id: 'ebitdaTtm', category: 'profitability', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['ebitda_ttm'],
    getNumeric: q => q.computed.ebitda_ttm,
    getValue: q => cr(q.computed.ebitda_ttm),
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'npTillQtr', category: 'profitability', highlight: true, hasDef: true,
    benchmarkKeys: ['net_profit_till_qtr'],
    getNumeric: q => q.computed.net_profit_till_qtr,
    getValue: q => cr(q.computed.net_profit_till_qtr),
    getYoY: q => q.yoy.net_profit_till_qtr,
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'revTillQtr', category: 'profitability', highlight: true, hasDef: true,
    benchmarkKeys: ['revenue_till_qtr'],
    getNumeric: q => q.computed.revenue_till_qtr,
    getValue: q => cr(q.computed.revenue_till_qtr),
    getYoY: q => q.yoy.revenue_till_qtr,
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'npTtm', category: 'profitability', hasDef: true,
    benchmarkKeys: ['net_profit_ttm'],
    getNumeric: q => q.computed.net_profit_ttm,
    getValue: q => cr(q.computed.net_profit_ttm),
    getYoY: q => q.yoy.net_profit_ttm,
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'revTtm', category: 'profitability', hasDef: true,
    benchmarkKeys: ['revenue_ttm'],
    getNumeric: q => q.computed.revenue_ttm,
    getValue: q => cr(q.computed.revenue_ttm),
    getYoY: q => q.yoy.revenue_ttm,
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'qoq', category: 'profitability', hasDef: true,
    benchmarkKeys: ['qoq_profit_momentum'],
    getNumeric: q => q.computed.qoq_profit_momentum,
    getValue: q => pct(q.computed.qoq_profit_momentum),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'nim', category: 'profitability', hasDef: true,
    benchmarkKeys: ['net_interest_margin'],
    getNumeric: q => q.computed.net_interest_margin,
    getValue: q => pct(q.computed.net_interest_margin),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'invYield', category: 'profitability', hasDef: true,
    benchmarkKeys: ['investment_yield'],
    getNumeric: q => q.computed.investment_yield,
    getValue: q => pct(q.computed.investment_yield),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'combined', category: 'profitability', hasDef: true,
    benchmarkKeys: ['combined_ratio'],
    getNumeric: q => q.computed.combined_ratio,
    getValue: q => pct(q.computed.combined_ratio),
    formatVal: v => fmtPct(v),
  },

  // Liquidity & Working Capital
  {
    id: 'currentRatio', category: 'liquidity', hasDef: true,
    benchmarkKeys: ['current_ratio'],
    getNumeric: q => q.computed.current_ratio,
    getValue: q => num(q.computed.current_ratio),
    formatVal: v => fmt(v),
  },
  {
    id: 'workingCapital', category: 'liquidity', hasDef: true,
    benchmarkKeys: ['working_capital'],
    getNumeric: q => q.computed.working_capital,
    getValue: q => cr(q.computed.working_capital),
    formatVal: v => fmtMoneyCompact(v),
  },
  {
    id: 'wcTurnover', category: 'liquidity', hasDef: true,
    benchmarkKeys: ['working_capital_turnover'],
    getNumeric: q => q.computed.working_capital_turnover,
    getValue: q => num(q.computed.working_capital_turnover),
    formatVal: v => fmt(v),
  },
  {
    id: 'bvps', category: 'liquidity', term: 'bookValue',
    benchmarkKeys: ['bvps'],
    getNumeric: q => q.computed.bvps,
    getValue: q => (q.computed.bvps == null ? DASH : fmtMoney(q.computed.bvps, true)),
    getYoY: q => q.yoy.bvps,
    formatVal: v => fmtMoney(v, true),
  },
  {
    id: 'l2a', category: 'liquidity', hasDef: true,
    benchmarkKeys: ['loan_to_asset'],
    getNumeric: q => q.computed.loan_to_asset,
    getValue: q => pct(q.computed.loan_to_asset),
    formatVal: v => fmtPct(v),
  },

  // Solvency & Leverage
  {
    id: 'de', category: 'solvency', hasDef: true,
    benchmarkKeys: ['debt_to_equity'],
    getNumeric: q => q.computed.debt_to_equity,
    getValue: q => fmt(q.computed.debt_to_equity),
    formatVal: v => fmt(v),
  },
  {
    id: 'intCov', category: 'solvency', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['interest_coverage'],
    getNumeric: q => q.computed.interest_coverage,
    getValue: q => num(q.computed.interest_coverage),
    formatVal: v => fmt(v),
  },
  {
    id: 'solvencyRatio', category: 'solvency', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['solvency_ratio'],
    getNumeric: q => q.computed.solvency_ratio,
    getValue: q => pct(q.computed.solvency_ratio),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'equityToAssets', category: 'solvency', hasDef: true,
    benchmarkKeys: ['equity_to_assets'],
    getNumeric: q => q.computed.equity_to_assets,
    getValue: q => pct(q.computed.equity_to_assets),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'assetCoverage', category: 'solvency', hasDef: true,
    benchmarkKeys: ['asset_coverage'],
    getNumeric: q => q.computed.asset_coverage,
    getValue: q => num(q.computed.asset_coverage),
    formatVal: v => fmt(v),
  },

  // Efficiency
  {
    id: 'assetTurnover', category: 'efficiency', hasDef: true,
    benchmarkKeys: ['asset_turnover'],
    getNumeric: q => q.computed.asset_turnover,
    getValue: q => fmtPct(q.computed.asset_turnover),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'fixedAsset', category: 'efficiency', hasDef: true,
    benchmarkKeys: ['fixed_asset_turnover'],
    getNumeric: q => q.computed.fixed_asset_turnover,
    getValue: q => num(q.computed.fixed_asset_turnover),
    formatVal: v => fmt(v),
  },
  {
    id: 'opExRatio', category: 'efficiency', hasDef: true,
    benchmarkKeys: ['operating_expense_ratio'],
    getNumeric: q => q.computed.operating_expense_ratio,
    getValue: q => pct(q.computed.operating_expense_ratio),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'eff', category: 'efficiency', hasDef: true,
    benchmarkKeys: ['efficiency_ratio'],
    getNumeric: q => q.computed.efficiency_ratio,
    getValue: q => pct(q.computed.efficiency_ratio),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'dso', category: 'efficiency', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['dso'],
    getNumeric: q => q.computed.dso,
    getValue: q => (q.computed.dso == null ? DASH : `${fmt(q.computed.dso, 0)} d`),
    formatVal: v => `${fmt(v, 0)} d`,
  },
  {
    id: 'revPerShare', category: 'efficiency', hasDef: true,
    benchmarkKeys: ['revenue_per_share'],
    getNumeric: q => q.computed.revenue_per_share,
    getValue: q => rs(q.computed.revenue_per_share),
    formatVal: v => fmtMoney(v, true),
  },

  // Cash Flow
  {
    id: 'cashFlowRatio', category: 'cashflow', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['cash_flow_ratio'],
    getNumeric: q => q.computed.cash_flow_ratio,
    getValue: q => num(q.computed.cash_flow_ratio),
    formatVal: v => fmt(v),
  },
  {
    id: 'cfoEbitda', category: 'cashflow', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['cfo_to_ebitda'],
    getNumeric: q => q.computed.cfo_to_ebitda,
    getValue: q => num(q.computed.cfo_to_ebitda),
    formatVal: v => fmt(v),
  },
  {
    id: 'cfoNetProfit', category: 'cashflow', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['cfo_to_net_profit'],
    getNumeric: q => q.computed.cfo_to_net_profit,
    getValue: q => num(q.computed.cfo_to_net_profit),
    formatVal: v => fmt(v),
  },
  {
    id: 'cfoRevenue', category: 'cashflow', hasDef: true, nfrsDependent: true,
    benchmarkKeys: ['cfo_to_revenue'],
    getNumeric: q => q.computed.cfo_to_revenue,
    getValue: q => pct(q.computed.cfo_to_revenue),
    formatVal: v => fmtPct(v),
  },

  // DuPont
  {
    id: 'dpNetMargin', category: 'dupont', hasDef: true,
    benchmarkKeys: ['dupont_net_margin'],
    getNumeric: q => q.computed.dupont_net_margin,
    getValue: q => pct(q.computed.dupont_net_margin),
    formatVal: v => fmtPct(v),
  },
  {
    id: 'dpAssetTurnover', category: 'dupont', hasDef: true,
    benchmarkKeys: ['dupont_asset_turnover'],
    getNumeric: q => q.computed.dupont_asset_turnover,
    getValue: q => fmt(q.computed.dupont_asset_turnover, 4),
    formatVal: v => fmt(v, 4),
  },
  {
    id: 'dpEquityMultiplier', category: 'dupont', hasDef: true,
    benchmarkKeys: ['dupont_equity_multiplier'],
    getNumeric: q => q.computed.dupont_equity_multiplier,
    getValue: q => fmt(q.computed.dupont_equity_multiplier),
    formatVal: v => fmt(v),
  },
  {
    id: 'dpRoe', category: 'dupont', highlight: true, term: 'roe', hasDef: true,
    benchmarkKeys: ['dupont_roe'],
    getNumeric: q => q.computed.dupont_roe,
    getValue: q => pct(q.computed.dupont_roe),
    formatVal: v => fmtPct(v),
  },
];

// Extra rows used by the simple view (they read figures that the balance sheet tab already shows).
const EXTRA_ROWS: RowDef[] = [
  { id: 'netProfit', getValue: raw('Net Profit'), getYoY: q => (q.yoy as unknown as Record<string, number | null> | undefined)?.['Net Profit'], hasDef: true },
  { id: 'revenue', getValue: q => smartFormat('Revenue', q.raw?.['Revenue'] ?? q.raw?.['Revenue from Contract with Customers'] ?? q.raw?.['Revenue from Operation'] ?? q.raw?.['Revenue from Operations'] ?? q.raw?.['Total Revenue'] ?? q.raw?.['Interest Income']), hasDef: true },
  { id: 'npl', getValue: raw('NPL'), term: 'npl' },
  { id: 'car', getValue: raw('CAR'), term: 'car' },
];

const ALL_ROWS = [...SCREEN1_ROWS, ...EXTRA_ROWS];

const RATIO_CATEGORY_ORDER: RatioCategory[] = [
  'valuation',
  'profitability',
  'liquidity',
  'solvency',
  'efficiency',
  'cashflow',
  'dupont',
];

const BS_SECTION_ORDER: BsSection[] = [
  'income',
  'assets',
  'liabilities',
  'equity',
  'regulatory',
  'perShare',
];

// Simple view: candidates in order of importance; the first 5 that have a value are shown.
const SIMPLE_BANK = ['netProfit', 'eps', 'bvps', 'npl', 'car', 'roe', 'nim'];
const SIMPLE_INSURANCE = ['netProfit', 'eps', 'bvps', 'roe', 'pe', 'combined'];
const SIMPLE_OTHER = ['revenue', 'netProfit', 'eps', 'bvps', 'roe', 'netMargin'];

// Published row names mapped to translation ids and glossary entries
const RAW_IDS: Record<string, string> = {
  'paid up capital': 'paidUpCapital',
  'total equity': 'totalEquity',
  'net profit': 'netProfit',
  'number of shares': 'numShares',
  'total assets': 'totalAssets',
  'operating profit': 'operatingProfit',
  'total operating profit': 'operatingProfit',
  'borrowings': 'borrowings',
  'loans and borrowings': 'borrowings',
  'reserve and surplus': 'reserves',
  'reserves and surplus': 'reserves',
  'reserves': 'reserves',
  'eps(rs.)': 'eps',
  'eps': 'eps',
  'roe': 'roe',
  'book value(rs.)': 'bookValue',
  'book value': 'bookValue',
  'interest income': 'interestIncome',
  'net interest income': 'netInterestIncome',
  'total operating income': 'totalOperatingIncome',
  'car': 'car',
  'loans and advances to customers': 'loans',
  'cost of funds': 'costOfFunds',
  'npl': 'npl',
  'deposits from customers': 'deposits',
  'eps reported': 'epsReported',
  'book value reported': 'bvReported',
  'roe reported': 'roeReported',
  'current liabilities': 'currentLiabilities',
  'current assets': 'currentAssets',
  'gross profit': 'grossProfit',
  'revenue': 'revenue',
  'revenue from contract with customers': 'revenue',
  'revenue from operation': 'revenue',
  'revenue from operations': 'revenue',
  'total revenue': 'totalRevenue',
  'loans and advances to bfis': 'loansBfis',
  'credit to deposit ratio': 'cdRatio',
  'cd ratio': 'cdRatio',
  'base rate': 'baseRate',
  'interest spread rate': 'spread',
  'distributable profit': 'distributable',
  'investment securities': 'invSecurities',
  'retained earnings': 'retained',
  'investments': 'investments',
  'investment': 'investments',
  'share premium': 'sharePremium',
  'net premium': 'netPremium',
  'net claim payment': 'netClaim',
  'total expenses': 'totalExpenses',
  'management expenses': 'mgmtExpenses',
  'insurance fund': 'insuranceFund',
  'gross premium': 'grossPremium',
  'ebitda': 'ebitda',
  'solvency ratio': 'solvency',
  // New NFRS & Balance Sheet keys
  'depreciation': 'depreciation',
  'depreciation and amortization': 'depreciation',
  'depreciation & amortization': 'depreciation',
  'finance cost': 'financeCost',
  'finance costs': 'financeCost',
  'finance expenses': 'financeCost',
  'interest expense': 'financeCost',
  'interest expenses': 'financeCost',
  'trade receivables': 'tradeReceivables',
  'trade and other receivables': 'tradeReceivables',
  'accounts receivable': 'tradeReceivables',
  'receivables': 'tradeReceivables',
  'inventories': 'inventories',
  'inventory': 'inventories',
  'cash and cash equivalents': 'cashAndEquivalents',
  'cash & cash equivalents': 'cashAndEquivalents',
  'cash and bank balances': 'cashAndEquivalents',
  'cash and bank': 'cashAndEquivalents',
  'operating expenses': 'operatingExpenses',
  'administrative expenses': 'operatingExpenses',
  'operating & administrative expenses': 'operatingExpenses',
  'cfo': 'cfo',
  'cash flow from operating activities': 'cfo',
  'operating cash flow': 'cfo',
  'net cash from operating activities': 'cfo',
  'profit before tax': 'profitBeforeTax',
  'pbt': 'profitBeforeTax',
  'profit before income tax': 'profitBeforeTax',
};

const RAW_TERMS: Record<string, GlossaryKey> = {
  car: 'car',
  npl: 'npl',
  eps: 'eps',
  roe: 'roe',
  bookValue: 'bookValue',
};

const RAW_DEFS = new Set([
  'depreciation',
  'financeCost',
  'tradeReceivables',
  'inventories',
  'cashAndEquivalents',
  'operatingExpenses',
  'cfo',
  'profitBeforeTax',
  'ebitda',
  'solvency',
  'cdRatio',
  'costOfFunds',
  'baseRate',
  'spread',
  'currentAssets',
  'currentLiabilities',
]);

const RAW_SECTIONS: Record<string, BsSection> = {
  revenue: 'income',
  totalRevenue: 'income',
  grossProfit: 'income',
  operatingProfit: 'income',
  ebitda: 'income',
  netProfit: 'income',
  distributable: 'income',
  interestIncome: 'income',
  netInterestIncome: 'income',
  totalOperatingIncome: 'income',
  netPremium: 'income',
  grossPremium: 'income',
  netClaim: 'income',
  totalExpenses: 'income',
  mgmtExpenses: 'income',
  operatingExpenses: 'income',
  depreciation: 'income',
  financeCost: 'income',
  profitBeforeTax: 'income',
  cfo: 'income',

  totalAssets: 'assets',
  currentAssets: 'assets',
  cashAndEquivalents: 'assets',
  tradeReceivables: 'assets',
  inventories: 'assets',
  loans: 'assets',
  loansBfis: 'assets',
  invSecurities: 'assets',
  investments: 'assets',

  currentLiabilities: 'liabilities',
  borrowings: 'liabilities',
  deposits: 'liabilities',
  insuranceFund: 'liabilities',

  paidUpCapital: 'equity',
  reserves: 'equity',
  retained: 'equity',
  sharePremium: 'equity',
  totalEquity: 'equity',

  car: 'regulatory',
  npl: 'regulatory',
  cdRatio: 'regulatory',
  baseRate: 'regulatory',
  spread: 'regulatory',
  costOfFunds: 'regulatory',
  solvency: 'regulatory',

  numShares: 'perShare',
  eps: 'perShare',
  epsReported: 'perShare',
  bookValue: 'perShare',
  bvReported: 'perShare',
  roe: 'perShare',
  roeReported: 'perShare',
};

const RAW_BENCHMARK_KEYS: Record<string, { keys: string[]; formatVal: (v: number) => string }> = {
  car: { keys: ['CAR', 'car'], formatVal: v => fmtPct(v) },
  npl: { keys: ['NPL', 'npl'], formatVal: v => fmtPct(v) },
  costOfFunds: { keys: ['Cost of funds', 'Cost of Funds', 'cost_of_funds', 'costOfFunds'], formatVal: v => fmtPct(v) },
  cdRatio: { keys: ['Credit To Deposit Ratio', 'Credit to Deposit Ratio', 'CD ratio', 'CD Ratio', 'cd_ratio', 'cdRatio'], formatVal: v => fmtPct(v) },
  solvency: { keys: ['solvency_ratio', 'Solvency Ratio', 'solvency'], formatVal: v => fmt(v) },
};

function inferBsSection(rawKey: string, rawId?: string): BsSection {
  if (rawId && RAW_SECTIONS[rawId]) return RAW_SECTIONS[rawId];
  const k = rawKey.toLowerCase();
  if (/(car|npl|solvency|spread|base rate|cost of fund|cd ratio|credit to deposit)/i.test(k)) return 'regulatory';
  if (/(eps|roe|book value|number of shares|reported)/i.test(k)) return 'perShare';
  if (/(liabilit|borrow|deposit|payable|insurance fund|debt)/i.test(k)) return 'liabilities';
  if (/(equity|capital|reserve|retained|surplus|share premium)/i.test(k)) return 'equity';
  if (/(asset|cash|receivable|inventor|loan|invest|property|plant)/i.test(k)) return 'assets';
  return 'income';
}

function resolveBenchmark(
  row: RowDef,
  benchmarks?: SectorBenchmarksResponse | null
): MetricBenchmark | null {
  if (!benchmarks?.metrics || !row.benchmarkKeys) return null;
  for (const key of row.benchmarkKeys) {
    const entry = benchmarks.metrics[key];
    if (entry && entry.count > 0 && (entry.median != null || entry.best != null)) {
      return entry;
    }
  }
  return null;
}

function getBenchmarkComparison(
  val: number | null | undefined,
  bm: MetricBenchmark | null,
  t: (k: string) => string
): { label: string; toneClass: string; icon: 'up' | 'down' | 'ok' | 'warn' } | null {
  if (val == null || Number.isNaN(val) || !bm) return null;

  if (bm.direction === 'band') {
    if (bm.p25 != null && bm.p75 != null) {
      const inside = val >= bm.p25 && val <= bm.p75;
      return inside
        ? { label: t('quarterly.bmInBand'), toneClass: 'text-success', icon: 'ok' }
        : { label: t('quarterly.bmOutBand'), toneClass: 'text-warning', icon: 'warn' };
    }
    return null;
  }

  if (bm.median == null) return null;
  if (bm.direction === 'higher_better') {
    return val >= bm.median
      ? { label: t('quarterly.bmAbove'), toneClass: 'text-success', icon: 'up' }
      : { label: t('quarterly.bmBelow'), toneClass: 'text-warning', icon: 'down' };
  }
  // lower_better
  return val <= bm.median
    ? { label: t('quarterly.bmBetter'), toneClass: 'text-success', icon: 'down' }
    : { label: t('quarterly.bmHigher'), toneClass: 'text-warning', icon: 'up' };
}

const BenchmarkStatusIcon = ({ icon }: { icon: 'up' | 'down' | 'ok' | 'warn' }) => {
  if (icon === 'up') return <TrendingUp className="h-3 w-3 shrink-0" aria-hidden="true" />;
  if (icon === 'down') return <TrendingDown className="h-3 w-3 shrink-0" aria-hidden="true" />;
  if (icon === 'ok') return <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />;
  return <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />;
};

// ── Metric label with its dynamic info button ────────────────────────────────
const MetricName = ({
  row,
  label,
  latestQ,
  benchmark,
  sectorLabel,
  symbol,
}: {
  row: RowDef;
  label: string;
  latestQ?: QuarterRecord;
  benchmark?: MetricBenchmark | null;
  sectorLabel?: string;
  symbol?: string;
}) => {
  const { t } = useT();

  const optionalT = (key: string, vars?: Record<string, string | number>): string | undefined => {
    const out = t(key, vars);
    return out === key ? undefined : out;
  };

  let staticText: string | undefined;
  if (!row.term) {
    if (row.rawId && RAW_DEFS.has(row.rawId)) {
      staticText = optionalT(`quarterly.def_raw_${row.rawId}`);
    } else if (row.hasDef) {
      staticText = optionalT(`quarterly.def_${row.id}`);
    }
  }

  const latestVal = latestQ ? row.getNumeric?.(latestQ) : undefined;
  const formattedLatest =
    latestVal != null && !Number.isNaN(latestVal)
      ? row.id === 'dso'
        ? `${fmt(latestVal, 0)} ${t('quarterly.unitDays')}`
        : row.formatVal
          ? row.formatVal(latestVal)
          : fmt(latestVal)
      : undefined;

  const dynamicReading =
    symbol && formattedLatest
      ? optionalT(`quarterly.dyn_${row.id}`, { val: formattedLatest, symbol })
      : undefined;

  const expectation = optionalT(`quarterly.exp_${row.id}`);

  const hasDynamicProps = !!dynamicReading || !!benchmark || !!expectation;

  return (
    <span className="inline-flex items-center gap-1.5 text-left">
      <span>{label}</span>
      {row.term ? (
        <Explain
          term={row.term}
          dynamicReading={dynamicReading}
          benchmark={benchmark}
          sectorLabel={sectorLabel}
          expectation={expectation}
          formatBenchmarkValue={row.formatVal}
        />
      ) : staticText || hasDynamicProps ? (
        <Explain
          title={label}
          text={staticText}
          dynamicReading={dynamicReading}
          benchmark={benchmark}
          sectorLabel={sectorLabel}
          expectation={expectation}
          formatBenchmarkValue={row.formatVal}
        />
      ) : null}
    </span>
  );
};

const SECTOR_GROUP_LABEL_KEY: Record<string, string> = {
  bank: 'secBank',
  hydro: 'secHydro',
  microfinance: 'secMicrofinance',
  insurance: 'secInsurance',
  finance: 'secFinance',
  manufacturing: 'secManufacturing',
  hotel: 'secHotel',
  investment: 'secInvestment',
  trading: 'secTrading',
};

// ── Phone layout: one card per metric ────────────────────────────────────────
const PREVIOUS_SHOWN = 3;

const MetricCard = ({
  row,
  label,
  displayQ,
  mode,
  sortable = false,
  selected = false,
  dimmed = false,
  onToggleSelect,
  benchmark,
  sectorLabel,
  symbol,
  onOpenManageNfrs,
}: {
  row: RowDef;
  label: string;
  displayQ: QuarterRecord[];
  mode: 'screen1' | 'screen2';
  sortable?: boolean;
  selected?: boolean;
  dimmed?: boolean;
  onToggleSelect?: (shiftKey: boolean) => void;
  benchmark?: MetricBenchmark | null;
  sectorLabel?: string;
  symbol?: string;
  onOpenManageNfrs?: () => void;
}) => {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const shiftPressedRef = useRef(false);
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: row.id, disabled: !sortable });

  const style: CSSProperties | undefined = sortable
    ? { transform: CSS.Translate.toString(transform), transition }
    : undefined;

  const latest = displayQ[displayQ.length - 1];
  const previous = displayQ.slice(0, -1).reverse(); // newest first
  const shown = open ? previous : previous.slice(0, PREVIOUS_SHOWN);
  const yoy = row.getYoY?.(latest);
  const fmtBm = row.formatVal ?? ((v: number) => fmt(v));
  const latestNumeric = row.getNumeric?.(latest);
  const status = getBenchmarkComparison(latestNumeric, benchmark ?? null, t);

  return (
    <div
      ref={sortable ? setNodeRef : undefined}
      style={style}
      className={`rounded-lg border p-3 transition-shadow ${
        selected ? 'border-primary/50 bg-primary/5' : 'border-border bg-card'
      } ${row.isPendingNfrs ? 'border-dashed bg-muted/20' : ''} ${
        isDragging ? 'relative z-10 opacity-90 shadow-md ring-1 ring-primary/40' : dimmed ? 'opacity-40' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2.5">
          {sortable && onToggleSelect && !row.isPendingNfrs && (
            <Checkbox
              checked={selected}
              onPointerDown={(e) => { shiftPressedRef.current = e.shiftKey; }}
              onCheckedChange={() => {
                onToggleSelect(shiftPressedRef.current);
                shiftPressedRef.current = false;
              }}
              aria-label={t('quarterly.selectRowAria', { label })}
              className="mt-1 shrink-0"
            />
          )}
          <div className="space-y-1">
            <p className="text-sm font-medium leading-relaxed text-foreground">
              <MetricName
                row={row}
                label={label}
                latestQ={latest}
                benchmark={benchmark}
                sectorLabel={sectorLabel}
                symbol={symbol}
              />
            </p>
            {row.isPendingNfrs && (
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="text-[11px] font-normal text-muted-foreground">
                  {t('quarterly.nfrsBadge')}
                </Badge>
                {onOpenManageNfrs && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={onOpenManageNfrs}
                    className="h-6 gap-1 px-2 text-xs text-primary"
                  >
                    <PlusCircle className="h-3 w-3" aria-hidden="true" />
                    {t('quarterly.nfrsQuickAddBtn')}
                  </Button>
                )}
              </div>
            )}
          </div>
        </div>
        {sortable && !row.isPendingNfrs && (
          <button
            type="button"
            ref={setActivatorNodeRef}
            {...attributes}
            {...listeners}
            aria-label={t('quarterly.dragRowAria', { label })}
            className="-mr-1 -mt-1 flex h-8 w-8 shrink-0 touch-none cursor-grab items-center justify-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:cursor-grabbing"
          >
            <GripVertical className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>

      {!row.isPendingNfrs && (
        <>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <p className="font-mono tabular-nums text-xl font-semibold text-primary">{row.getValue(latest)}</p>
            <span className="font-mono text-xs text-muted-foreground">{latest.quarter_label}</span>
          </div>
          {row.getYoY && (
            <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
              {t('quarterly.vsLastYear')} <YoYChip value={yoy} />
            </p>
          )}
          {benchmark && (benchmark.median != null || benchmark.best != null) && (
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-muted/40 px-2.5 py-1.5 text-xs">
              {benchmark.median != null && (
                <span className="inline-flex items-center gap-1 font-mono tabular-nums text-muted-foreground">
                  <span>{t('quarterly.bmCardMedian', { val: fmtBm(benchmark.median) })}</span>
                  {status && (
                    <span className={`inline-flex items-center gap-0.5 font-sans font-medium ${status.toneClass}`}>
                      <BenchmarkStatusIcon icon={status.icon} />
                      {status.label}
                    </span>
                  )}
                </span>
              )}
              {benchmark.best != null && (
                <span className="font-mono tabular-nums text-muted-foreground">
                  {t('quarterly.bmCardBest', { symbol: benchmark.best.symbol, val: fmtBm(benchmark.best.value) })}
                </span>
              )}
            </div>
          )}
          {previous.length > 0 && (
            <dl className="mt-2 grid grid-cols-1 gap-y-1 border-t border-border pt-2 text-xs">
              {shown.map(q => (
                <div key={`${q.fy}-${q.quarter}`} className="flex items-baseline justify-between gap-2">
                  <dt className="font-mono text-muted-foreground">{q.quarter_label}</dt>
                  <dd className="font-mono tabular-nums">
                    {row.getValue(q)}
                    {mode === 'screen1' && row.getYoY && (
                      <span className="ml-2"><YoYChip value={row.getYoY(q)} /></span>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {previous.length > PREVIOUS_SHOWN && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="mt-1 h-11 w-full text-xs"
              onClick={() => setOpen(o => !o)}
              aria-expanded={open}
            >
              {open ? t('common.seeLess') : t('common.seeMore')}
            </Button>
          )}
        </>
      )}
    </div>
  );
};

// ── Desktop table row (sortable when not in simple mode) ──────────────────────
const SortableTableRow = ({
  row,
  rowIdx,
  label,
  mode,
  latestQ,
  tableQuarters,
  sortable,
  selected = false,
  dimmed = false,
  onToggleSelect,
  showBenchmarkCols = false,
  benchmark,
  sectorLabel,
  symbol,
  onOpenManageNfrs,
}: {
  row: RowDef;
  rowIdx: number;
  label: string;
  mode: 'screen1' | 'screen2';
  latestQ: QuarterRecord;
  tableQuarters: QuarterRecord[];
  sortable: boolean;
  selected?: boolean;
  dimmed?: boolean;
  onToggleSelect?: (shiftKey: boolean) => void;
  showBenchmarkCols?: boolean;
  benchmark?: MetricBenchmark | null;
  sectorLabel?: string;
  symbol?: string;
  onOpenManageNfrs?: () => void;
}) => {
  const { t } = useT();
  const shiftPressedRef = useRef(false);
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: row.id, disabled: !sortable || !!row.isPendingNfrs });

  const style: CSSProperties | undefined =
    sortable && !row.isPendingNfrs
      ? { transform: CSS.Translate.toString(transform), transition }
      : undefined;

  const fmtBm = row.formatVal ?? ((v: number) => fmt(v));
  const latestNumeric = row.getNumeric?.(latestQ);
  const status = getBenchmarkComparison(latestNumeric, benchmark ?? null, t);

  return (
    <tr
      ref={sortable && !row.isPendingNfrs ? setNodeRef : undefined}
      style={style}
      className={`border-b border-border/50 transition-colors
        ${row.highlight ? 'font-semibold' : ''}
        ${row.isPendingNfrs
          ? 'bg-muted/20 text-muted-foreground'
          : isDragging
            ? 'relative z-10 bg-card opacity-90 shadow-md'
            : dimmed
              ? 'bg-primary/5 opacity-40'
              : selected
                ? 'bg-primary/5 hover:bg-primary/10'
                : rowIdx % 2 === 0
                  ? 'bg-background hover:bg-muted/50'
                  : 'bg-muted/20 hover:bg-muted/50'}`}
    >
      <td className="px-4 py-3 leading-relaxed text-foreground">
        <div className="flex items-center gap-2">
          {sortable && !row.isPendingNfrs && (
            <>
              <button
                type="button"
                ref={setActivatorNodeRef}
                {...attributes}
                {...listeners}
                aria-label={t('quarterly.dragRowAria', { label })}
                className="-ml-1.5 flex h-7 w-6 shrink-0 touch-none cursor-grab items-center justify-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground active:cursor-grabbing"
              >
                <GripVertical className="h-4 w-4" aria-hidden="true" />
              </button>
              {onToggleSelect && (
                <Checkbox
                  checked={selected}
                  onPointerDown={(e) => { shiftPressedRef.current = e.shiftKey; }}
                  onCheckedChange={() => {
                    onToggleSelect(shiftPressedRef.current);
                    shiftPressedRef.current = false;
                  }}
                  aria-label={t('quarterly.selectRowAria', { label })}
                  className="shrink-0"
                />
              )}
            </>
          )}
          <div className="flex flex-col">
            <div className="flex flex-wrap items-center gap-2">
              <MetricName
                row={row}
                label={label}
                latestQ={latestQ}
                benchmark={benchmark}
                sectorLabel={sectorLabel}
                symbol={symbol}
              />
              {row.isPendingNfrs && (
                <Badge variant="outline" className="text-[11px] font-normal text-muted-foreground">
                  {t('quarterly.nfrsBadge')}
                </Badge>
              )}
            </div>
            {mode === 'screen1' && row.getYoY && !row.isPendingNfrs && (
              <span className="mt-0.5 text-xs font-normal text-muted-foreground">{t('quarterly.vsLastYear')}</span>
            )}
          </div>
        </div>
      </td>

      {mode === 'screen2' && sortable && (
        <td className="px-3 py-3 text-center align-middle">
          {row.getYoY
            ? <YoYChip value={row.getYoY(latestQ)} />
            : <span className="text-xs text-muted-foreground">{DASH}</span>}
        </td>
      )}

      {showBenchmarkCols && (
        <>
          <td className="px-3 py-3 text-right font-mono tabular-nums text-xs">
            {benchmark && benchmark.median != null ? (
              <div className="flex flex-col items-end gap-0.5">
                <span className="text-foreground">{fmtBm(benchmark.median)}</span>
                {status && (
                  <span className={`inline-flex items-center gap-0.5 font-sans text-[11px] font-medium ${status.toneClass}`}>
                    <BenchmarkStatusIcon icon={status.icon} />
                    {status.label}
                  </span>
                )}
              </div>
            ) : (
              <span className="text-muted-foreground">{DASH}</span>
            )}
          </td>
          <td className="px-3 py-3 text-right font-mono tabular-nums text-xs">
            {benchmark && benchmark.best != null ? (
              <div className="flex flex-col items-end gap-0.5">
                <span className="font-medium text-foreground">{fmtBm(benchmark.best.value)}</span>
                <span className="text-[11px] text-muted-foreground">{benchmark.best.symbol}</span>
              </div>
            ) : (
              <span className="text-muted-foreground">{DASH}</span>
            )}
          </td>
        </>
      )}

      {row.isPendingNfrs ? (
        <td colSpan={tableQuarters.length} className="px-4 py-3 text-right text-xs">
          <div className="inline-flex items-center gap-2">
            <span className="text-muted-foreground">
              {t(`quarterly.nfrsNeedHint_${row.id}`) !== `quarterly.nfrsNeedHint_${row.id}`
                ? t(`quarterly.nfrsNeedHint_${row.id}`)
                : t('quarterly.nfrsBadge')}
            </span>
            {onOpenManageNfrs && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onOpenManageNfrs}
                className="h-7 gap-1 px-2.5 text-xs"
              >
                <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                {t('quarterly.nfrsQuickAddBtn')}
              </Button>
            )}
          </div>
        </td>
      ) : (
        tableQuarters.map((q, i) => (
          <td
            key={`${q.fy}-${q.quarter}`}
            className={`px-4 py-3 text-right font-mono tabular-nums
              ${i === 0 ? 'font-semibold text-primary' : 'text-foreground'}`}
          >
            <div className="flex flex-col items-end">
              <span>{row.getValue(q)}</span>
              {mode === 'screen1' && row.getYoY && (
                <div className="mt-0.5 font-normal">
                  <YoYChip value={row.getYoY(q)} />
                </div>
              )}
            </div>
          </td>
        ))
      )}
    </tr>
  );
};

// ── Main component ────────────────────────────────────────────────────────────
const orderKeyOf = (row: RowDef): string => row.orderKey ?? row.id;

export const QuarterlyDataTable = ({
  quarters,
  mode,
  sector: sectorProp,
  simple = false,
  onShowAll,
  benchmarks,
  sectorLabel: sectorLabelProp,
  symbol,
  onOpenManageNfrs,
}: QuarterlyDataTableProps) => {
  const { t } = useT();

  const displayQ = useMemo(
    () => (mode === 'screen1' ? quarters : quarters.filter(q => q.raw && Object.keys(q.raw).length > 0)),
    [mode, quarters]
  );

  const rawSector = sectorProp ?? displayQ[0]?.sector ?? '';
  const sector = rawSector.toLowerCase();
  const sectorGroup = getSectorGroup(rawSector);
  const sectorLabelKey = SECTOR_GROUP_LABEL_KEY[sectorGroup];
  const resolvedSectorLabel =
    sectorLabelProp || (sectorLabelKey ? t(`quarterly.${sectorLabelKey}`) : rawSector || t('quarterly.secOther'));

  const [savedOrder, setSavedOrder] = useState<string[]>(() => loadRowOrder(mode, sectorGroup));
  const [selectionState, setSelectionState] = useState(() => loadRowSelection(mode, sectorGroup));
  const [activeDragId, setActiveDragId] = useState<string | null>(null);
  const [ratioCategory, setRatioCategory] = useState<'all' | RatioCategory>('all');
  const [bsFilter, setBsFilter] = useState<BsFilter>('all');
  const [showMissingInTable, setShowMissingInTable] = useState(false);

  const lastSelectedKeyRef = useRef<string | null>(null);
  const headerShiftPressedRef = useRef(false);

  useEffect(() => {
    setSavedOrder(loadRowOrder(mode, sectorGroup));
    setSelectionState(loadRowSelection(mode, sectorGroup));
    setRatioCategory('all');
    setBsFilter('all');
    lastSelectedKeyRef.current = null;
  }, [mode, sectorGroup]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  );

  const isBankOrMicro = sector.includes('bank') || sector.includes('microfinance') || sector.includes('laghubitta');
  const isBfi = isBankOrMicro || sectorGroup === 'finance';
  const isInsurance = sector.includes('insurance');
  const isCapitalHeavy =
    sector.includes('hydro') ||
    sector.includes('manufactur') ||
    sector.includes('hotel') ||
    sector.includes('trading') ||
    sector.includes('telecom');

  const labelOf = (row: RowDef): string => row.label ?? t(`quarterly.row_${row.id}`);

  const { baseVisibleRows, missingNfrsRows } = useMemo(() => {
    let rows: RowDef[] = [];
    const pendingNfrs: RowDef[] = [];

    if (simple) {
      const latest = displayQ[displayQ.length - 1];
      const ids = isBankOrMicro ? SIMPLE_BANK : isInsurance ? SIMPLE_INSURANCE : SIMPLE_OTHER;
      rows = ids
        .map(id => ALL_ROWS.find(r => r.id === id))
        .filter((r): r is RowDef => !!r && !!latest && r.getValue(latest) !== DASH)
        .slice(0, 5);
      return { baseVisibleRows: rows, missingNfrsRows: pendingNfrs };
    }

    if (mode === 'screen1') {
      const applicable = SCREEN1_ROWS.filter(row => {
        const id = row.id;
        if (id === 'nim' || id === 'l2a' || id === 'eff') return isBfi;
        if (id === 'invYield' || id === 'combined') return isInsurance;
        if (id === 'fixedAsset') return isCapitalHeavy;
        if (
          id === 'de' ||
          id === 'intCov' ||
          id === 'currentRatio' ||
          id === 'workingCapital' ||
          id === 'wcTurnover' ||
          id === 'assetCoverage' ||
          id === 'opExRatio' ||
          id === 'ebitdaTtm' ||
          id === 'dso' ||
          id === 'cashFlowRatio' ||
          id === 'cfoEbitda' ||
          id === 'cfoNetProfit' ||
          id === 'cfoRevenue'
        ) {
          return !isBfi && !isInsurance;
        }
        if (id === 'solvencyRatio') return !isBfi;
        return true;
      });

      for (const r of applicable) {
        const hasAnyValue = displayQ.some(q => r.getValue(q) !== DASH);
        if (hasAnyValue) {
          rows.push(r);
        } else if (r.nfrsDependent) {
          pendingNfrs.push({ ...r, isPendingNfrs: true });
        }
      }

      return { baseVisibleRows: rows, missingNfrsRows: pendingNfrs };
    }

    // Balance Sheet tab (mode === 'screen2')
    const rawKeysOrder =
      displayQ.length > 0 && displayQ[displayQ.length - 1].raw_keys_order
        ? displayQ[displayQ.length - 1].raw_keys_order!
        : [];

    const allKeys = new Set(rawKeysOrder);
    displayQ.forEach(q => {
      if (q.raw) Object.keys(q.raw).forEach(key => allKeys.add(key));
    });

    const usedOrderKeys = new Set<string>();
    const rawRows: RowDef[] = Array.from(allKeys).map(key => {
      const rawId = RAW_IDS[key.toLowerCase().trim()];
      const preferredOrderKey = rawId ? `raw:${rawId}` : key.toLowerCase().trim();
      const orderKey = usedOrderKeys.has(preferredOrderKey) ? key.toLowerCase().trim() : preferredOrderKey;
      usedOrderKeys.add(orderKey);
      const bmSpec = rawId ? RAW_BENCHMARK_KEYS[rawId] : undefined;
      return {
        id: key,
        orderKey,
        rawId,
        label: rawId ? t(`quarterly.raw_${rawId}`) : key,
        term: rawId ? RAW_TERMS[rawId] : undefined,
        bsSection: inferBsSection(key, rawId),
        benchmarkKeys: bmSpec?.keys,
        formatVal: bmSpec?.formatVal,
        getNumeric: (q: QuarterRecord) => q.raw?.[key],
        getValue: (q: QuarterRecord) => smartFormat(key, q.raw?.[key]),
        getYoY: (q: QuarterRecord) => (q.yoy as unknown as Record<string, number | null> | undefined)?.[key],
      };
    });

    // Sort in logical statement section order by default (unless user saved a custom drag order)
    rawRows.sort((a, b) => {
      const sa = BS_SECTION_ORDER.indexOf(a.bsSection ?? 'income');
      const sb = BS_SECTION_ORDER.indexOf(b.bsSection ?? 'income');
      return sa - sb;
    });

    return { baseVisibleRows: rawRows, missingNfrsRows: pendingNfrs };
  }, [simple, mode, displayQ, isBankOrMicro, isBfi, isInsurance, isCapitalHeavy, t]);

  const visibleRows = useMemo(
    () => (simple ? baseVisibleRows : applyRowOrder(baseVisibleRows, savedOrder)),
    [simple, baseVisibleRows, savedOrder]
  );

  // Filter rows by selected category (screen1) or section pill (screen2)
  const categoryFilteredRows = useMemo(() => {
    if (simple) return visibleRows;
    if (mode === 'screen1') {
      if (ratioCategory === 'all') return visibleRows;
      return visibleRows.filter(r => r.category === ratioCategory);
    }
    if (bsFilter === 'all') return visibleRows;
    if (bsFilter === 'balance_sheet') {
      return visibleRows.filter(r => r.bsSection === 'assets' || r.bsSection === 'liabilities' || r.bsSection === 'equity');
    }
    if (bsFilter === 'income') return visibleRows.filter(r => r.bsSection === 'income');
    if (bsFilter === 'regulatory') return visibleRows.filter(r => r.bsSection === 'regulatory');
    return visibleRows.filter(r => r.bsSection === 'perShare');
  }, [simple, mode, visibleRows, ratioCategory, bsFilter]);

  const selectedKeySet = useMemo(() => new Set(selectionState.keys), [selectionState.keys]);
  const selectedInTable = useMemo(
    () => visibleRows.filter(r => selectedKeySet.has(orderKeyOf(r))),
    [visibleRows, selectedKeySet]
  );
  const isFocusActive = !simple && selectionState.selectedOnly && selectedInTable.length > 0;
  const displayedRows = isFocusActive
    ? selectedInTable.filter(r => categoryFilteredRows.includes(r))
    : categoryFilteredRows;

  // Group headers are shown when viewing All without custom drag order or focus filter
  const showSectionHeaders =
    !simple &&
    savedOrder.length === 0 &&
    !isFocusActive &&
    ((mode === 'screen1' && ratioCategory === 'all') || (mode === 'screen2' && bsFilter === 'all'));

  const availableRatioCategories = useMemo(() => {
    if (mode !== 'screen1' || simple) return [];
    const present = new Set<RatioCategory>();
    visibleRows.forEach(r => { if (r.category) present.add(r.category); });
    if (showMissingInTable) {
      missingNfrsRows.forEach(r => { if (r.category) present.add(r.category); });
    }
    return RATIO_CATEGORY_ORDER.filter(c => present.has(c));
  }, [mode, simple, visibleRows, missingNfrsRows, showMissingInTable]);

  const availableBsFilters = useMemo(() => {
    if (mode !== 'screen2' || simple) return [];
    const filters: BsFilter[] = ['all'];
    if (visibleRows.some(r => r.bsSection === 'assets' || r.bsSection === 'liabilities' || r.bsSection === 'equity')) {
      filters.push('balance_sheet');
    }
    if (visibleRows.some(r => r.bsSection === 'income')) filters.push('income');
    if (visibleRows.some(r => r.bsSection === 'regulatory')) filters.push('regulatory');
    if (visibleRows.some(r => r.bsSection === 'perShare')) filters.push('per_share');
    return filters;
  }, [mode, simple, visibleRows]);

  const updateSelection = (nextKeys: string[], nextSelectedOnly: boolean) => {
    const deduped = Array.from(new Set(nextKeys));
    const safeSelectedOnly = deduped.length > 0 ? nextSelectedOnly : false;
    const next = { keys: deduped, selectedOnly: safeSelectedOnly };
    setSelectionState(next);
    saveRowSelection(mode, sectorGroup, next);
  };

  const handleToggleRow = (row: RowDef, shiftKey: boolean) => {
    const key = orderKeyOf(row);
    const nextSet = new Set(selectionState.keys);
    const shouldSelect = !nextSet.has(key);

    if (shiftKey && lastSelectedKeyRef.current) {
      const a = displayedRows.findIndex(r => orderKeyOf(r) === lastSelectedKeyRef.current);
      const b = displayedRows.findIndex(r => orderKeyOf(r) === key);
      if (a >= 0 && b >= 0) {
        const [start, end] = a < b ? [a, b] : [b, a];
        for (let i = start; i <= end; i++) {
          const rangeKey = orderKeyOf(displayedRows[i]);
          if (shouldSelect) nextSet.add(rangeKey);
          else nextSet.delete(rangeKey);
        }
        lastSelectedKeyRef.current = key;
        updateSelection(Array.from(nextSet), selectionState.selectedOnly);
        return;
      }
    }

    if (shouldSelect) nextSet.add(key);
    else nextSet.delete(key);
    lastSelectedKeyRef.current = key;
    updateSelection(Array.from(nextSet), selectionState.selectedOnly);
  };

  const allDisplayedSelected = displayedRows.length > 0 && displayedRows.every(r => selectedKeySet.has(orderKeyOf(r)));
  const someDisplayedSelected = !allDisplayedSelected && displayedRows.some(r => selectedKeySet.has(orderKeyOf(r)));

  const handleToggleSelectAll = () => {
    const nextSet = new Set(selectionState.keys);
    if (allDisplayedSelected) {
      displayedRows.forEach(r => nextSet.delete(orderKeyOf(r)));
    } else {
      displayedRows.forEach(r => nextSet.add(orderKeyOf(r)));
    }
    updateSelection(Array.from(nextSet), selectionState.selectedOnly);
  };

  const handleMoveSelectedToTop = () => {
    if (selectedInTable.length === 0) return;
    const reordered = moveSelectedToTop(visibleRows, selectedKeySet, orderKeyOf);
    const baseOrder = savedOrder.length > 0 ? savedOrder : visibleRows.map(orderKeyOf);
    const nextOrder = mergeVisibleOrder(baseOrder, reordered.map(orderKeyOf));
    setSavedOrder(nextOrder);
    saveRowOrder(mode, sectorGroup, nextOrder);
  };

  const handleToggleSelectedOnly = () => {
    if (selectedInTable.length === 0) return;
    updateSelection(selectionState.keys, !selectionState.selectedOnly);
  };

  const handleClearSelection = () => {
    clearRowSelection(mode, sectorGroup);
    setSelectionState({ keys: [], selectedOnly: false });
    lastSelectedKeyRef.current = null;
  };

  const handleDragStart = (event: DragStartEvent) => {
    setActiveDragId(String(event.active.id));
  };

  const handleDragCancel = () => {
    setActiveDragId(null);
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    setActiveDragId(null);
    if (!over || active.id === over.id) return;

    const activeRow = displayedRows.find(r => r.id === active.id);
    const overRow = displayedRows.find(r => r.id === over.id);
    if (!activeRow || !overRow) return;

    const activeKey = orderKeyOf(activeRow);
    const overKey = orderKeyOf(overRow);

    const reordered = selectedKeySet.has(activeKey) && selectedInTable.length > 1
      ? moveSelectedBlock(displayedRows, selectedKeySet, orderKeyOf, activeKey, overKey)
      : (() => {
          const oldIndex = displayedRows.findIndex(r => r.id === active.id);
          const newIndex = displayedRows.findIndex(r => r.id === over.id);
          return oldIndex >= 0 && newIndex >= 0 ? arrayMove(displayedRows, oldIndex, newIndex) : displayedRows;
        })();

    const baseOrder = savedOrder.length > 0 ? savedOrder : visibleRows.map(orderKeyOf);
    const nextOrder = mergeVisibleOrder(baseOrder, reordered.map(orderKeyOf));
    setSavedOrder(nextOrder);
    saveRowOrder(mode, sectorGroup, nextOrder);
  };

  const handleResetOrder = () => {
    clearRowOrder(mode, sectorGroup);
    setSavedOrder([]);
  };

  const pendingRowsFiltered = useMemo(() => {
    if (!showMissingInTable || mode !== 'screen1' || simple) return [];
    if (ratioCategory === 'all') return missingNfrsRows;
    return missingNfrsRows.filter(r => r.category === ratioCategory);
  }, [showMissingInTable, mode, simple, ratioCategory, missingNfrsRows]);

  if (displayQ.length === 0) {
    return (
      <div className="py-12 text-center leading-relaxed text-muted-foreground">
        {t('quarterly.noQuarters')}
      </div>
    );
  }

  const latestQ = displayQ[displayQ.length - 1];
  const hasDuPont = !simple && latestQ?.computed?.dupont_roe !== undefined && latestQ?.computed?.dupont_roe !== null;
  const tableQuarters = [...displayQ].reverse();
  const rowIds = displayedRows.map(r => r.id);

  const showBenchmarkCols =
    !simple &&
    !!benchmarks &&
    Object.keys(benchmarks.metrics || {}).length > 0 &&
    displayedRows.some(r => !!resolveBenchmark(r, benchmarks));

  const totalColSpan =
    1 + (mode === 'screen2' && !simple ? 1 : 0) + (showBenchmarkCols ? 2 : 0) + tableQuarters.length;

  const activeDragRow = activeDragId ? displayedRows.find(r => r.id === activeDragId) ?? null : null;
  const isGroupDrag = !!activeDragRow && selectedKeySet.has(orderKeyOf(activeDragRow)) && selectedInTable.length > 1;
  const dragOverlayContent = activeDragRow ? (
    <div className="inline-flex items-center gap-2 rounded-md border border-primary/40 bg-card px-3 py-2 text-sm font-medium text-foreground shadow-md">
      <GripVertical className="h-4 w-4 text-primary" aria-hidden="true" />
      <span>
        {isGroupDrag
          ? t('quarterly.movingGroupBadge', { label: labelOf(activeDragRow), n: selectedInTable.length - 1 })
          : labelOf(activeDragRow)}
      </span>
    </div>
  ) : null;

  return (
    <div className="space-y-4">
      {/* Category / Section filter pills */}
      {!simple && mode === 'screen1' && availableRatioCategories.length > 1 && (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('quarterly.ratiosTitle')}>
          <Button
            type="button"
            variant={ratioCategory === 'all' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setRatioCategory('all')}
            className="h-8 px-3 text-xs"
          >
            {t('quarterly.cat_all')}
          </Button>
          {availableRatioCategories.map(cat => (
            <Button
              key={cat}
              type="button"
              variant={ratioCategory === cat ? 'default' : 'outline'}
              size="sm"
              onClick={() => setRatioCategory(cat)}
              className="h-8 px-3 text-xs"
            >
              {t(`quarterly.cat_${cat}`)}
            </Button>
          ))}
        </div>
      )}

      {!simple && mode === 'screen2' && availableBsFilters.length > 2 && (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('quarterly.balanceTitle')}>
          {availableBsFilters.map(filterKey => (
            <Button
              key={filterKey}
              type="button"
              variant={bsFilter === filterKey ? 'default' : 'outline'}
              size="sm"
              onClick={() => setBsFilter(filterKey)}
              className="h-8 px-3 text-xs"
            >
              {t(`quarterly.secFilter_${filterKey}`)}
            </Button>
          ))}
        </div>
      )}

      {/* Drag & selection toolbar */}
      {!simple && visibleRows.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/60 bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
          {selectedInTable.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-foreground">
                {t('quarterly.selectedCount', { n: selectedInTable.length })}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleMoveSelectedToTop}
                className="h-7 gap-1.5 px-2.5 text-xs"
              >
                <ArrowUpToLine className="h-3.5 w-3.5" aria-hidden="true" />
                {t('quarterly.moveToTop')}
              </Button>
              <Button
                type="button"
                variant={isFocusActive ? 'secondary' : 'outline'}
                size="sm"
                onClick={handleToggleSelectedOnly}
                aria-pressed={isFocusActive}
                className={`h-7 gap-1.5 px-2.5 text-xs ${isFocusActive ? 'border border-primary/40 bg-primary/10 text-primary' : ''}`}
              >
                <Filter className="h-3.5 w-3.5" aria-hidden="true" />
                {isFocusActive ? t('quarterly.showAllRows') : t('quarterly.showSelectedOnly')}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={handleClearSelection}
                className="h-7 gap-1 px-2 text-xs text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                {t('quarterly.clearSelection')}
              </Button>
            </div>
          ) : (
            <span>{t('quarterly.dragHint', { sector: resolvedSectorLabel })}</span>
          )}

          {savedOrder.length > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={handleResetOrder}
              className="ml-auto h-7 gap-1.5 px-2.5 text-xs text-muted-foreground hover:text-foreground"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              {t('quarterly.resetOrder')}
            </Button>
          )}
        </div>
      )}

      {/* Phone: cards */}
      {simple ? (
        <div className="space-y-3 md:hidden">
          {displayedRows.map(row => (
            <MetricCard
              key={row.id}
              row={row}
              label={labelOf(row)}
              displayQ={displayQ}
              mode={mode}
              benchmark={resolveBenchmark(row, benchmarks)}
              sectorLabel={resolvedSectorLabel}
              symbol={symbol}
            />
          ))}
        </div>
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDragCancel={handleDragCancel}
        >
          <SortableContext items={rowIds} strategy={verticalListSortingStrategy}>
            <div className="space-y-3 md:hidden">
              {displayedRows.map((row, idx) => {
                const key = orderKeyOf(row);
                const isSelected = selectedKeySet.has(key);
                const dimmed = isGroupDrag && isSelected && row.id !== activeDragId;
                const prevRow = idx > 0 ? displayedRows[idx - 1] : null;
                const showGroupTitle =
                  showSectionHeaders &&
                  (mode === 'screen1'
                    ? row.category && row.category !== prevRow?.category
                    : row.bsSection && row.bsSection !== prevRow?.bsSection);

                return (
                  <div key={row.id} className="space-y-2">
                    {showGroupTitle && (
                      <h4 className="pt-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                        {mode === 'screen1'
                          ? t(`quarterly.cat_${row.category}`)
                          : t(`quarterly.bsSec_${row.bsSection}`)}
                      </h4>
                    )}
                    <MetricCard
                      row={row}
                      label={labelOf(row)}
                      displayQ={displayQ}
                      mode={mode}
                      sortable
                      selected={isSelected}
                      dimmed={dimmed}
                      onToggleSelect={(shiftKey) => handleToggleRow(row, shiftKey)}
                      benchmark={resolveBenchmark(row, benchmarks)}
                      sectorLabel={resolvedSectorLabel}
                      symbol={symbol}
                      onOpenManageNfrs={onOpenManageNfrs}
                    />
                  </div>
                );
              })}

              {pendingRowsFiltered.map(row => (
                <MetricCard
                  key={row.id}
                  row={row}
                  label={labelOf(row)}
                  displayQ={displayQ}
                  mode={mode}
                  benchmark={resolveBenchmark(row, benchmarks)}
                  sectorLabel={resolvedSectorLabel}
                  symbol={symbol}
                  onOpenManageNfrs={onOpenManageNfrs}
                />
              ))}
            </div>
          </SortableContext>
          <DragOverlay>{dragOverlayContent}</DragOverlay>
        </DndContext>
      )}

      {/* Tablet and desktop: table */}
      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
        onDragCancel={handleDragCancel}
      >
        <div className="hidden overflow-x-auto rounded-lg border border-border md:block">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="bg-muted/50">
                <th className="w-60 border-b border-border px-4 py-3 text-left font-semibold text-muted-foreground">
                  <div className="flex items-center gap-2">
                    {!simple && (
                      <Checkbox
                        checked={allDisplayedSelected ? true : someDisplayedSelected ? 'indeterminate' : false}
                        onPointerDown={(e) => { headerShiftPressedRef.current = e.shiftKey; }}
                        onCheckedChange={() => {
                          headerShiftPressedRef.current = false;
                          handleToggleSelectAll();
                        }}
                        aria-label={t('quarterly.selectAllRowsAria')}
                        className="ml-6 shrink-0"
                      />
                    )}
                    <span>{mode === 'screen2' && !simple ? t('quarterly.colParticular') : t('quarterly.colMetric')}</span>
                  </div>
                </th>
                {mode === 'screen2' && !simple && (
                  <th className="w-24 border-b border-border px-3 py-3 text-center text-xs font-semibold text-muted-foreground">
                    {t('quarterly.colYoY')}
                  </th>
                )}
                {showBenchmarkCols && (
                  <>
                    <th className="w-28 border-b border-border px-3 py-3 text-right text-xs font-semibold text-muted-foreground">
                      {t('quarterly.colSectorMedian')}
                    </th>
                    <th className="w-28 border-b border-border px-3 py-3 text-right text-xs font-semibold text-muted-foreground">
                      {t('quarterly.colSectorBest')}
                    </th>
                  </>
                )}
                {tableQuarters.map((q, i) => (
                  <th
                    key={`${q.fy}-${q.quarter}`}
                    className={`border-b border-border px-4 py-3 text-right font-mono text-xs font-semibold
                      ${i === 0 ? 'text-primary' : 'text-muted-foreground'}`}
                  >
                    {q.quarter_label}
                  </th>
                ))}
              </tr>
            </thead>
            <SortableContext items={rowIds} strategy={verticalListSortingStrategy}>
              <tbody>
                {displayedRows.map((row, rowIdx) => {
                  const key = orderKeyOf(row);
                  const isSelected = selectedKeySet.has(key);
                  const dimmed = isGroupDrag && isSelected && row.id !== activeDragId;
                  const prevRow = rowIdx > 0 ? displayedRows[rowIdx - 1] : null;
                  const showDivider =
                    showSectionHeaders &&
                    (mode === 'screen1'
                      ? row.category && row.category !== prevRow?.category
                      : row.bsSection && row.bsSection !== prevRow?.bsSection);

                  return (
                    <Fragment key={row.id}>
                      {showDivider && (
                        <tr className="bg-muted/40">
                          <td
                            colSpan={totalColSpan}
                            className="border-y border-border px-4 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground"
                          >
                            {mode === 'screen1'
                              ? t(`quarterly.cat_${row.category}`)
                              : t(`quarterly.bsSec_${row.bsSection}`)}
                          </td>
                        </tr>
                      )}
                      <SortableTableRow
                        row={row}
                        rowIdx={rowIdx}
                        label={labelOf(row)}
                        mode={mode}
                        latestQ={latestQ}
                        tableQuarters={tableQuarters}
                        sortable={!simple}
                        selected={isSelected}
                        dimmed={dimmed}
                        onToggleSelect={(shiftKey) => handleToggleRow(row, shiftKey)}
                        showBenchmarkCols={showBenchmarkCols}
                        benchmark={resolveBenchmark(row, benchmarks)}
                        sectorLabel={resolvedSectorLabel}
                        symbol={symbol}
                        onOpenManageNfrs={onOpenManageNfrs}
                      />
                    </Fragment>
                  );
                })}

                {pendingRowsFiltered.map((row, idx) => (
                  <SortableTableRow
                    key={`pending-${row.id}`}
                    row={row}
                    rowIdx={displayedRows.length + idx}
                    label={labelOf(row)}
                    mode={mode}
                    latestQ={latestQ}
                    tableQuarters={tableQuarters}
                    sortable={false}
                    showBenchmarkCols={showBenchmarkCols}
                    benchmark={resolveBenchmark(row, benchmarks)}
                    sectorLabel={resolvedSectorLabel}
                    symbol={symbol}
                    onOpenManageNfrs={onOpenManageNfrs}
                  />
                ))}
              </tbody>
            </SortableContext>
          </table>
        </div>
        <DragOverlay>{dragOverlayContent}</DragOverlay>
      </DndContext>

      {/* Missing NFRS PDF / Quick Add group */}
      {!simple && mode === 'screen1' && missingNfrsRows.length > 0 && (
        <div className="rounded-lg border border-dashed border-border bg-muted/20 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-sm font-semibold text-foreground">
                  {t('quarterly.nfrsPendingTitle', { n: missingNfrsRows.length })}
                </h4>
                <Badge variant="outline" className="text-xs font-normal text-muted-foreground">
                  {t('quarterly.nfrsBadge')}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                {t('quarterly.nfrsPendingDesc', { sector: resolvedSectorLabel })}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setShowMissingInTable(prev => !prev)}
                className="h-8 px-3 text-xs"
              >
                {showMissingInTable ? t('quarterly.nfrsToggleHide') : t('quarterly.nfrsToggleShow')}
              </Button>
              {onOpenManageNfrs && (
                <Button
                  type="button"
                  variant="default"
                  size="sm"
                  onClick={onOpenManageNfrs}
                  className="h-8 gap-1.5 px-3 text-xs"
                >
                  <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  {t('quarterly.nfrsQuickAddBtn')}
                </Button>
              )}
            </div>
          </div>

          {!showMissingInTable && (
            <div className="mt-3 flex flex-wrap gap-2">
              {missingNfrsRows.map(row => (
                <div
                  key={row.id}
                  className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-2.5 py-1 text-xs text-foreground"
                >
                  <MetricName
                    row={row}
                    label={labelOf(row)}
                    latestQ={latestQ}
                    benchmark={resolveBenchmark(row, benchmarks)}
                    sectorLabel={resolvedSectorLabel}
                    symbol={symbol}
                  />
                  <span className="text-muted-foreground">
                    · {t(`quarterly.nfrsNeedHint_${row.id}`) !== `quarterly.nfrsNeedHint_${row.id}`
                      ? t(`quarterly.nfrsNeedHint_${row.id}`)
                      : t('quarterly.nfrsBadge')}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {simple && onShowAll && (
        <Button type="button" variant="outline" className="h-11 w-full sm:w-auto" onClick={onShowAll}>
          {t('quarterly.showAll')}
        </Button>
      )}

      {mode === 'screen1' && hasDuPont && (
        <div className="space-y-4 rounded-lg border border-border bg-card/50 p-4 md:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-3">
            <h4 className="text-sm font-semibold leading-relaxed text-foreground">
              {t('quarterly.dupontTitle', { quarter: latestQ.quarter_label })}
            </h4>
            <Badge className="border-primary/20 bg-primary/10 text-xs font-bold text-primary" variant="outline">
              {t('quarterly.dupontRoe', { value: fmtPercent(latestQ.computed.dupont_roe, 2, false) })}
            </Badge>
          </div>

          <div className="grid grid-cols-1 gap-6 pt-2 md:grid-cols-3">
            <div className="space-y-2">
              <div className="flex justify-between gap-2 text-xs">
                <span className="font-medium text-muted-foreground">{t('quarterly.dupontMargin')}</span>
                <span className="font-mono tabular-nums font-semibold text-foreground">{fmtPercent(latestQ.computed.dupont_net_margin, 2, false)}</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Math.max(0, latestQ.computed.dupont_net_margin || 0))}%` }} />
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{t('quarterly.dupontMarginNote')}</p>
            </div>

            <div className="space-y-2">
              <div className="flex justify-between gap-2 text-xs">
                <span className="font-medium text-muted-foreground">{t('quarterly.dupontTurnover')}</span>
                <span className="font-mono tabular-nums font-semibold text-foreground">{t('quarterly.times', { n: latestQ.computed.dupont_asset_turnover ?? DASH })}</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, (latestQ.computed.dupont_asset_turnover || 0) * 100)}%` }} />
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{t('quarterly.dupontTurnoverNote')}</p>
            </div>

            <div className="space-y-2">
              <div className="flex justify-between gap-2 text-xs">
                <span className="font-medium text-muted-foreground">{t('quarterly.dupontLeverage')}</span>
                <span className="font-mono tabular-nums font-semibold text-foreground">{t('quarterly.times', { n: latestQ.computed.dupont_equity_multiplier ?? DASH })}</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, ((latestQ.computed.dupont_equity_multiplier || 1) / 15) * 100)}%` }} />
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{t('quarterly.dupontLeverageNote')}</p>
            </div>
          </div>

          <p className="border-t border-border/50 pt-3 text-center font-mono text-xs leading-relaxed text-muted-foreground">
            {t('quarterly.dupontFormula', {
              roe: fmtPercent(latestQ.computed.dupont_roe, 2, false),
              margin: fmtPercent(latestQ.computed.dupont_net_margin, 2, false),
              turnover: t('quarterly.times', { n: latestQ.computed.dupont_asset_turnover ?? DASH }),
              leverage: t('quarterly.times', { n: latestQ.computed.dupont_equity_multiplier ?? DASH }),
            })}
          </p>
        </div>
      )}
    </div>
  );
};
