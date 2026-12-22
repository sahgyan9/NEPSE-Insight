import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowLeft, GitCompareArrows } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { Footer } from '@/components/Footer';
import { Header } from '@/components/Header';
import {
  CompareControls,
  MAX_COMPARE_STOCKS,
  MIN_COMPARE_STOCKS,
  type ComparedStock,
  type DividendEntry,
  type SectorBenchmarkValue,
  type SectorBenchmarks,
  type StockMeta,
} from '@/components/compare/CompareControls';
import { CompareMatrix } from '@/components/compare/CompareMatrix';
import { CompareTrendCharts } from '@/components/compare/CompareTrendCharts';
import { toast } from '@/hooks/use-toast';
import { useApiKey } from '@/hooks/useApiKey';
import { useT } from '@/i18n';
import { getSectorGroup } from '@/lib/quarterlyRowOrder';
import { getPriceHistory } from '@/services/priceHistoryApi';
import {
  fetchQuarterlyData,
  getQuarterlyData,
  listQuarterlyStocks,
} from '@/services/quarterlyApi';
import { useMySymbols, useSectorScreen } from '@/services/sectorScreenApi';
import { fetchStockData } from '@/services/sharebazaarApi';
import type { SymbolListItem, SymbolQuarterlyData } from '@/types/quarterly';

const BASE = import.meta.env.DEV ? '/api/nepse-server' : 'http://localhost:8002';
const DEFAULT_COMPARE_PAIR = ['SAHAS', 'MSHL'];

const parseSymbolsParam = (raw: string | null): string[] => {
  if (!raw) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of raw.split(',')) {
    const sym = part.trim().toUpperCase();
    if (sym && !seen.has(sym)) {
      seen.add(sym);
      out.push(sym);
      if (out.length >= MAX_COMPARE_STOCKS) break;
    }
  }
  return out;
};

const toNum = (v: unknown): number | null => {
  const n = Number(v);
  return v !== null && v !== undefined && v !== '' && Number.isFinite(n) ? n : null;
};

const normalizeBenchmarks = (payload: any, fallbackSector: string): SectorBenchmarks | null => {
  if (!payload || typeof payload !== 'object') return null;
  const metrics: Record<string, SectorBenchmarkValue> = {};

  const parseEntry = (v: any): SectorBenchmarkValue | null => {
    if (!v || typeof v !== 'object') return null;
    const bestObj = v.best && typeof v.best === 'object' ? v.best : null;
    const bestVal = bestObj ? toNum(bestObj.value) : toNum(v.best ?? v.top ?? v.sector_best);
    const bestSymbol = bestObj && typeof bestObj.symbol === 'string' ? bestObj.symbol : null;
    return {
      median: toNum(v.median ?? v.p50 ?? v.sector_median),
      best: bestVal,
      bestSymbol,
    };
  };

  let resolvedSector = String(payload.sector || fallbackSector);
  let resolvedCount: number | undefined =
    typeof payload.count === 'number'
      ? payload.count
      : typeof payload.peer_count === 'number'
        ? payload.peer_count
        : undefined;

  if (payload.sectors && typeof payload.sectors === 'object') {
    const entries = Object.entries<any>(payload.sectors);
    const match =
      entries.find(([k]) => k.toLowerCase() === fallbackSector.toLowerCase()) ?? entries[0];
    if (match) {
      resolvedSector = match[0];
      const secBlock = match[1];
      if (typeof secBlock?.symbol_count === 'number') resolvedCount = secBlock.symbol_count;
      if (secBlock?.metrics && typeof secBlock.metrics === 'object') {
        for (const [k, v] of Object.entries<any>(secBlock.metrics)) {
          const parsed = parseEntry(v);
          if (parsed) metrics[k] = parsed;
        }
      }
    }
  } else if (payload.metrics && typeof payload.metrics === 'object') {
    for (const [k, v] of Object.entries<any>(payload.metrics)) {
      const parsed = parseEntry(v);
      if (parsed) metrics[k] = parsed;
    }
  } else if (payload.benchmarks && typeof payload.benchmarks === 'object') {
    for (const [k, v] of Object.entries<any>(payload.benchmarks)) {
      const parsed = parseEntry(v);
      if (parsed) metrics[k] = parsed;
    }
  } else if (payload.medians || payload.best || payload.bests) {
    const medMap = payload.medians || {};
    const bestMap = payload.best || payload.bests || {};
    for (const k of new Set([...Object.keys(medMap), ...Object.keys(bestMap)])) {
      metrics[k] = { median: toNum(medMap[k]), best: toNum(bestMap[k]) };
    }
  }

  return {
    sector: resolvedSector,
    count: resolvedCount,
    metrics,
  };
};

async function fetchBenchmarksForSector(sector: string): Promise<SectorBenchmarks | null> {
  if (!sector) return null;
  try {
    const res = await fetch(
      `${BASE}/api/quarterly/benchmarks?sector=${encodeURIComponent(sector)}`,
    );
    if (!res.ok) return null;
    const json = await res.json();
    return normalizeBenchmarks(json, sector);
  } catch {
    return null;
  }
}

async function fetchStockBundle(symbol: string): Promise<{
  quarterly: SymbolQuarterlyData | null;
  meta: StockMeta | null;
  dividends: DividendEntry[];
}> {
  const sym = symbol.toUpperCase();

  const [qRes, quoteRes, fundRes, divRes] = await Promise.allSettled([
    getQuarterlyData(sym),
    fetchStockData(sym),
    fetch(`${BASE}/api/stock/${encodeURIComponent(sym)}`).then((r) => (r.ok ? r.json() : null)),
    fetch(`${BASE}/api/dividends/history/${encodeURIComponent(sym)}`).then((r) =>
      r.ok ? r.json() : null,
    ),
  ]);

  const quarterly = qRes.status === 'fulfilled' ? qRes.value : null;
  const quote = quoteRes.status === 'fulfilled' ? quoteRes.value : null;
  const fund = fundRes.status === 'fulfilled' ? fundRes.value : null;
  const divJson = divRes.status === 'fulfilled' ? divRes.value : null;

  let high52w = toNum(fund?.['52_week_high']);
  let low52w = toNum(fund?.['52_week_low']);

  if (high52w == null || low52w == null) {
    try {
      const ph = await getPriceHistory(sym, { range: '1y' });
      if (high52w == null) high52w = toNum(ph?.stats?.high52w);
      if (low52w == null) low52w = toNum(ph?.stats?.low52w);
    } catch {
      // Price history optional when unavailable
    }
  }

  const ltp = toNum(quote?.ltp) ?? toNum(fund?.last_traded_price);
  const meta: StockMeta = {
    symbol: sym,
    companyName:
      String(quarterly?.company_name || quote?.company_name || fund?.name || '').trim() || sym,
    sector: String(quarterly?.sector || fund?.sector || '').trim(),
    ltp,
    change: toNum(quote?.change),
    changePercent: toNum(quote?.changePercent),
    high52w,
    low52w,
    marketCap: toNum(fund?.market_cap),
    paidUpCapital: toNum(fund?.paid_up_capital),
    promoterHolding: toNum(fund?.promoter_holding),
    publicHolding: toNum(fund?.public_holding),
    sharesOutstanding: toNum(fund?.shares_outstanding),
  };

  const dividends: DividendEntry[] = Array.isArray(divJson?.history) ? divJson.history : [];

  return { quarterly, meta, dividends };
}

const ComparePage = () => {
  const { t } = useT();
  const { apiKey, setApiKey } = useApiKey();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlSymbols = useMemo(() => parseSymbolsParam(searchParams.get('symbols')), [searchParams]);

  const [selectedSymbols, setSelectedSymbols] = useState<string[]>(() =>
    urlSymbols.length > 0 ? urlSymbols : DEFAULT_COMPARE_PAIR,
  );
  const [allStocks, setAllStocks] = useState<SymbolListItem[]>([]);
  const [stockDataMap, setStockDataMap] = useState<Record<string, ComparedStock>>({});
  const [benchmarks, setBenchmarks] = useState<SectorBenchmarks | null>(null);
  const [isFetchingSymbol, setIsFetchingSymbol] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const { data: mySymbols } = useMySymbols();
  const { data: sectorScreen } = useSectorScreen();

  // Load available quarterly stocks list; fall back to held/first stocks if default pair absent
  const loadStockList = useCallback(async () => {
    const list = await listQuarterlyStocks();
    setAllStocks(list);
    return list;
  }, []);

  const initializedRef = useRef(false);
  useEffect(() => {
    loadStockList().then((list) => {
      if (initializedRef.current) return;
      initializedRef.current = true;
      if (urlSymbols.length > 0 || list.length === 0) return;

      const available = new Set(list.filter((s) => s?.symbol).map((s) => s.symbol.toUpperCase()));
      const hasDefault = DEFAULT_COMPARE_PAIR.every((s) => available.has(s));
      if (!hasDefault) {
        const fallback = list.slice(0, 2).map((s) => s.symbol.toUpperCase());
        if (fallback.length > 0) setSelectedSymbols(fallback);
      }
    });
  }, [loadStockList, urlSymbols.length]);

  // Keep URL ?symbols=... synchronized in both directions
  const prevUrlRef = useRef(searchParams.get('symbols') || '');
  useEffect(() => {
    const currentUrlStr = searchParams.get('symbols') || '';
    if (currentUrlStr !== prevUrlRef.current) {
      prevUrlRef.current = currentUrlStr;
      const parsed = parseSymbolsParam(currentUrlStr);
      if (parsed.length > 0 && parsed.join(',') !== selectedSymbols.join(',')) {
        setSelectedSymbols(parsed);
        return;
      }
    }

    const desired = selectedSymbols.join(',');
    if (desired && currentUrlStr !== desired) {
      const next = new URLSearchParams(searchParams);
      next.set('symbols', desired);
      prevUrlRef.current = desired;
      setSearchParams(next, { replace: true });
    } else if (!desired && currentUrlStr) {
      const next = new URLSearchParams(searchParams);
      next.delete('symbols');
      prevUrlRef.current = '';
      setSearchParams(next, { replace: true });
    }
  }, [selectedSymbols, searchParams, setSearchParams]);

  // Fetch per-symbol data whenever selectedSymbols or refreshTick changes
  useEffect(() => {
    let cancelled = false;

    for (const sym of selectedSymbols) {
      setStockDataMap((prev) => {
        const existing = prev[sym];
        if (existing && !existing.loading && refreshTick === 0) return prev;
        return {
          ...prev,
          [sym]: existing
            ? { ...existing, loading: true }
            : { symbol: sym, quarterly: null, meta: null, dividends: [], loading: true },
        };
      });

      fetchStockBundle(sym)
        .then((bundle) => {
          if (cancelled) return;
          setStockDataMap((prev) => ({
            ...prev,
            [sym]: {
              symbol: sym,
              quarterly: bundle.quarterly,
              meta: bundle.meta,
              dividends: bundle.dividends,
              loading: false,
            },
          }));
        })
        .catch((err) => {
          if (cancelled) return;
          setStockDataMap((prev) => ({
            ...prev,
            [sym]: {
              symbol: sym,
              quarterly: null,
              meta: null,
              dividends: [],
              loading: false,
              error: err instanceof Error ? err.message : String(err),
            },
          }));
        });
    }

    return () => {
      cancelled = true;
    };
  }, [selectedSymbols, refreshTick]);

  const comparedStocks: ComparedStock[] = useMemo(
    () =>
      selectedSymbols.map(
        (sym) =>
          stockDataMap[sym] ?? {
            symbol: sym,
            quarterly: null,
            meta: null,
            dividends: [],
            loading: true,
          },
      ),
    [selectedSymbols, stockDataMap],
  );

  // Determine benchmark sector (primary stock's sector) and check if all selected share a sector
  const { primarySector, mixedSectors } = useMemo(() => {
    const sectors = comparedStocks
      .map((s) => s.quarterly?.sector || s.meta?.sector || '')
      .filter(Boolean);
    const primary = sectors[0] || '';
    const groups = new Set(sectors.map((sec) => getSectorGroup(sec)));
    return { primarySector: primary, mixedSectors: groups.size > 1 };
  }, [comparedStocks]);

  useEffect(() => {
    let cancelled = false;
    if (!primarySector) {
      setBenchmarks(null);
      return;
    }
    fetchBenchmarksForSector(primarySector).then((b) => {
      if (!cancelled) setBenchmarks(b);
    });
    return () => {
      cancelled = true;
    };
  }, [primarySector, refreshTick]);

  const handleAddSymbol = useCallback((symbol: string) => {
    const sym = symbol.trim().toUpperCase();
    if (!sym) return;
    setSelectedSymbols((prev) => {
      if (prev.includes(sym) || prev.length >= MAX_COMPARE_STOCKS) return prev;
      return [...prev, sym];
    });
  }, []);

  const handleRemoveSymbol = useCallback((symbol: string) => {
    const sym = symbol.trim().toUpperCase();
    setSelectedSymbols((prev) => prev.filter((s) => s !== sym));
  }, []);

  const handleResetDefault = useCallback(() => {
    setSelectedSymbols(DEFAULT_COMPARE_PAIR);
  }, []);

  const handleFetchMissing = useCallback(
    async (symbol: string) => {
      const sym = symbol.trim().toUpperCase();
      if (!sym) return;
      setIsFetchingSymbol(sym);
      try {
        await fetchQuarterlyData(sym);
        await loadStockList();
        const bundle = await fetchStockBundle(sym);
        setStockDataMap((prev) => ({
          ...prev,
          [sym]: {
            symbol: sym,
            quarterly: bundle.quarterly,
            meta: bundle.meta,
            dividends: bundle.dividends,
            loading: false,
          },
        }));
        handleAddSymbol(sym);
      } catch (err) {
        toast({
          title: t('compare.toastFetchFail', { symbol: sym }),
          description:
            err instanceof Error ? err.message : t('compare.toastFetchFailBody'),
          variant: 'destructive',
        });
      } finally {
        setIsFetchingSymbol(null);
      }
    },
    [handleAddSymbol, loadStockList, t],
  );

  const handleRefreshAll = useCallback(() => {
    setStockDataMap({});
    setRefreshTick((n) => n + 1);
    loadStockList();
  }, [loadStockList]);

  const anyLoading = comparedStocks.some((s) => s.loading);

  return (
    <div className="min-h-screen bg-background">
      <Header onRefresh={handleRefreshAll} isRefreshing={anyLoading} />

      <main className="container max-w-7xl px-4 py-6">
        <div className="mb-4 md:mb-6">
          <Link to="/">
            <Button variant="ghost" size="sm" className="h-11 gap-2 md:h-9">
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
              {t('compare.back')}
            </Button>
          </Link>
        </div>

        <div className="mb-6 md:mb-8">
          <h1 className="mb-2 flex items-center gap-3 text-2xl font-bold leading-snug md:text-3xl">
            <GitCompareArrows className="h-7 w-7 shrink-0 text-primary md:h-8 md:w-8" aria-hidden="true" />
            {t('compare.title')}
          </h1>
          <p className="max-w-3xl leading-relaxed text-muted-foreground">
            {t('compare.intro')}
          </p>
        </div>

        <div className="space-y-6">
          <ErrorBoundary label={t('compare.title')}>
            <CompareControls
              selectedSymbols={selectedSymbols}
              comparedStocks={comparedStocks}
              allStocks={allStocks}
              mySymbols={mySymbols}
              sectorScreen={sectorScreen?.sectors}
              isFetchingSymbol={isFetchingSymbol}
              onAddSymbol={handleAddSymbol}
              onRemoveSymbol={handleRemoveSymbol}
              onResetDefault={handleResetDefault}
              onFetchMissing={handleFetchMissing}
            />
          </ErrorBoundary>

          {comparedStocks.length < MIN_COMPARE_STOCKS ? (
            <section className="surface flex min-h-[220px] flex-col items-center justify-center gap-2 p-6 text-center">
              <GitCompareArrows className="h-10 w-10 text-muted-foreground/50" aria-hidden="true" />
              <h2 className="text-base font-semibold text-foreground">
                {t('compare.needTwoTitle')}
              </h2>
              <p className="max-w-md text-sm text-muted-foreground">
                {t('compare.needTwoBody')}
              </p>
            </section>
          ) : (
            <>
              <ErrorBoundary label={t('compare.matrixTitle')}>
                <CompareMatrix
                  stocks={comparedStocks}
                  benchmarks={benchmarks}
                  benchmarkSector={primarySector}
                  primarySymbol={comparedStocks[0]?.symbol ?? ''}
                  mixedSectors={mixedSectors}
                />
              </ErrorBoundary>

              <ErrorBoundary label={t('compare.trendTitle')}>
                <CompareTrendCharts stocks={comparedStocks} />
              </ErrorBoundary>
            </>
          )}
        </div>
      </main>

      <Footer apiKey={apiKey} onApiKeyChange={setApiKey} />
    </div>
  );
};

export default ComparePage;
