// src/services/priceHistoryApi.ts
// API service layer for daily OHLCV price history and position stats (Flask :8002)

const BASE = import.meta.env.DEV
  ? '/api/nepse-server'
  : 'http://localhost:8002';

export type PriceSeriesType = 'adjusted' | 'raw';
export type PriceRange = '3m' | '6m' | '1y' | '3y' | '5y' | 'all';

export const PRICE_RANGES: PriceRange[] = ['3m', '6m', '1y', '3y', '5y', 'all'];
export const DEFAULT_PRICE_RANGE: PriceRange = '3y';
const PRICE_RANGE_STORAGE_KEY = 'pi.priceHistory.range';

export function isPriceRange(value: string | null | undefined): value is PriceRange {
  return !!value && (PRICE_RANGES as string[]).includes(value);
}

export function loadStoredPriceRange(): PriceRange {
  try {
    const saved = localStorage.getItem(PRICE_RANGE_STORAGE_KEY);
    if (isPriceRange(saved)) return saved;
  } catch {
    // Ignore storage errors (e.g. private mode)
  }
  return DEFAULT_PRICE_RANGE;
}

export function saveStoredPriceRange(range: PriceRange): void {
  try {
    localStorage.setItem(PRICE_RANGE_STORAGE_KEY, range);
  } catch {
    // Ignore storage errors
  }
}

export interface PriceBar {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number;
  volume: number | null;
}

export interface PriceHistoryStats {
  latestClose: number;
  latestDate: string;
  allTimeHigh: number;
  allTimeHighDate: string;
  pctFromAth: number;
  high52w: number;
  low52w: number;
  pctIn52wRange: number;
  percentile3y: number | null;
  daysIn3y: number;
  totalTradingDays: number;
}

export interface PriceHistoryResponse {
  symbol: string;
  series: PriceSeriesType;
  range: PriceRange;
  source?: string | null;
  fetchedAt?: string | null;
  stats: PriceHistoryStats;
  prices: PriceBar[];
}

export async function getPriceHistory(
  symbol: string,
  opts: { series?: PriceSeriesType; range?: PriceRange } = {}
): Promise<PriceHistoryResponse> {
  const sym = symbol.trim().toUpperCase();
  const params = new URLSearchParams();
  if (opts.series) params.set('series', opts.series);
  if (opts.range) params.set('range', opts.range);
  const qs = params.toString();
  const url = `${BASE}/api/prices/${encodeURIComponent(sym)}${qs ? `?${qs}` : ''}`;

  const res = await fetch(url);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || `Failed to load price history for ${sym} (${res.status})`);
  }
  return res.json() as Promise<PriceHistoryResponse>;
}
