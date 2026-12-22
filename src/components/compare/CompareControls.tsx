import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Check,
  Download,
  Loader2,
  Minus,
  Plus,
  RotateCcw,
  Search,
  TrendingDown,
  TrendingUp,
  X,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { SECTOR_PALETTE } from '@/components/charts';
import { useT } from '@/i18n';
import { fmtMoney, fmtNumber, fmtPercent } from '@/i18n/format';
import { getSectorGroup } from '@/lib/quarterlyRowOrder';
import { cn } from '@/lib/utils';
import type { MySymbols, ScreenStock } from '@/services/sectorScreenApi';
import type { SymbolListItem, SymbolQuarterlyData } from '@/types/quarterly';

/** Distinct colorblind-safe series colors shared across header cards and charts. */
export const COMPARE_SERIES_COLORS = [
  SECTOR_PALETTE[0],
  SECTOR_PALETTE[1],
  SECTOR_PALETTE[2],
  SECTOR_PALETTE[3],
] as const;

export const MAX_COMPARE_STOCKS = 4;
export const MIN_COMPARE_STOCKS = 2;

export interface StockMeta {
  symbol: string;
  companyName: string;
  sector: string;
  ltp: number | null;
  change: number | null;
  changePercent: number | null;
  high52w: number | null;
  low52w: number | null;
  marketCap: number | null;
  paidUpCapital: number | null;
  promoterHolding: number | null;
  publicHolding: number | null;
  sharesOutstanding: number | null;
}

export interface DividendEntry {
  fiscalYear: string;
  bonusPercent: number;
  cashPercent: number;
  totalPercent: number;
  bookClosureDateAD?: string | null;
  bookClosureDateBS?: string | null;
}

export interface ComparedStock {
  symbol: string;
  quarterly: SymbolQuarterlyData | null;
  meta: StockMeta | null;
  dividends: DividendEntry[];
  loading: boolean;
  error?: string | null;
}

export interface SectorBenchmarkValue {
  median: number | null;
  best: number | null;
  bestSymbol?: string | null;
}

export interface SectorBenchmarks {
  sector: string;
  count?: number;
  metrics: Record<string, SectorBenchmarkValue>;
}

const SECTOR_NAME_KEYS: [string, string][] = [
  ['bank', 'secBank'],
  ['hydro', 'secHydro'],
  ['microfinance', 'secMicrofinance'],
  ['manufacturing', 'secManufacturing'],
  ['processing', 'secManufacturing'],
  ['insurance', 'secInsurance'],
  ['finance', 'secFinance'],
  ['hotel', 'secHotel'],
  ['tourism', 'secHotel'],
  ['investment', 'secInvestment'],
  ['trading', 'secTrading'],
];

export const getSectorStyle = (sector: string = '', t: (key: string) => string) => {
  const s = (sector || '').toLowerCase();
  const nameKey = SECTOR_NAME_KEYS.find(([word]) => s.includes(word))?.[1];
  const label = nameKey ? t(`quarterly.${nameKey}`) : sector || t('quarterly.secOther');
  if (s.includes('bank')) return { color: 'bg-green-500/10 text-green-700 border-green-500/20', label };
  if (s.includes('hydro')) return { color: 'bg-blue-500/10 text-blue-700 border-blue-500/20', label };
  if (s.includes('microfinance')) return { color: 'bg-purple-500/10 text-purple-700 border-purple-500/20', label };
  if (s.includes('manufacturing') || s.includes('processing')) return { color: 'bg-orange-500/10 text-orange-700 border-orange-500/20', label };
  if (s.includes('insurance')) return { color: 'bg-pink-500/10 text-pink-700 border-pink-500/20', label };
  if (s.includes('finance')) return { color: 'bg-yellow-500/10 text-yellow-700 border-yellow-500/20', label };
  if (s.includes('hotel') || s.includes('tourism')) return { color: 'bg-teal-500/10 text-teal-700 border-teal-500/20', label };
  if (s.includes('investment')) return { color: 'bg-indigo-500/10 text-indigo-700 border-indigo-500/20', label };
  if (s.includes('trading')) return { color: 'bg-cyan-500/10 text-cyan-700 border-cyan-500/20', label };
  return { color: 'bg-muted text-muted-foreground border-border', label };
};

interface CompareControlsProps {
  selectedSymbols: string[];
  comparedStocks: ComparedStock[];
  allStocks: SymbolListItem[];
  mySymbols?: MySymbols;
  sectorScreen?: Record<string, ScreenStock[]>;
  isFetchingSymbol: string | null;
  onAddSymbol: (symbol: string) => void;
  onRemoveSymbol: (symbol: string) => void;
  onResetDefault: () => void;
  onFetchMissing: (symbol: string) => void;
}

export const CompareControls = ({
  selectedSymbols,
  comparedStocks,
  allStocks,
  mySymbols,
  sectorScreen,
  isFetchingSymbol,
  onAddSymbol,
  onRemoveSymbol,
  onResetDefault,
  onFetchMissing,
}: CompareControlsProps) => {
  const { t } = useT();
  const [query, setQuery] = useState('');
  const [dropdownOpen, setDropdownOpen] = useState(false);

  const selectedSet = useMemo(() => new Set(selectedSymbols), [selectedSymbols]);
  const availableQuarterlySet = useMemo(
    () => new Set(allStocks.filter((s) => s?.symbol).map((s) => s.symbol.toUpperCase())),
    [allStocks],
  );
  const atLimit = selectedSymbols.length >= MAX_COMPARE_STOCKS;

  const filteredSuggestions = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list = allStocks.filter((s) => {
      if (!s?.symbol) return false;
      if (!q) return !selectedSet.has(s.symbol.toUpperCase());
      const sym = s.symbol.toUpperCase();
      const name = (s.company_name || '').toUpperCase();
      return sym.includes(q) || name.includes(q);
    });
    return list
      .sort((a, b) => {
        const aExact = a.symbol.toUpperCase() === q ? 0 : a.symbol.toUpperCase().startsWith(q) ? 1 : 2;
        const bExact = b.symbol.toUpperCase() === q ? 0 : b.symbol.toUpperCase().startsWith(q) ? 1 : 2;
        if (aExact !== bExact) return aExact - bExact;
        return a.symbol.localeCompare(b.symbol);
      })
      .slice(0, 12);
  }, [allStocks, query, selectedSet]);

  const heldChips = useMemo(() => {
    if (!mySymbols) return [];
    return Object.keys(mySymbols.held)
      .filter((sym) => availableQuarterlySet.has(sym))
      .sort((a, b) => a.localeCompare(b));
  }, [mySymbols, availableQuarterlySet]);

  const primaryStock = comparedStocks[0];
  const primarySector =
    primaryStock?.quarterly?.sector ||
    primaryStock?.meta?.sector ||
    allStocks.find((s) => s.symbol === selectedSymbols[0])?.sector ||
    '';

  const sameSectorPeers = useMemo(() => {
    if (!primarySector) return [];
    const primaryGroup = getSectorGroup(primarySector);
    const rankedOrder = new Map<string, number>();

    if (sectorScreen) {
      for (const [secName, list] of Object.entries(sectorScreen)) {
        if (getSectorGroup(secName) === primaryGroup) {
          list.forEach((item, idx) => {
            const sym = item.symbol.toUpperCase();
            if (!rankedOrder.has(sym)) rankedOrder.set(sym, item.rank ?? idx + 1);
          });
        }
      }
    }

    return allStocks
      .filter((s) => {
        if (!s?.symbol) return false;
        const sym = s.symbol.toUpperCase();
        if (selectedSet.has(sym)) return false;
        return getSectorGroup(s.sector) === primaryGroup;
      })
      .sort((a, b) => {
        const ra = rankedOrder.get(a.symbol.toUpperCase()) ?? 9999;
        const rb = rankedOrder.get(b.symbol.toUpperCase()) ?? 9999;
        if (ra !== rb) return ra - rb;
        return a.symbol.localeCompare(b.symbol);
      })
      .slice(0, 8);
  }, [primarySector, sectorScreen, allStocks, selectedSet]);

  const handlePick = (symbol: string) => {
    const sym = symbol.trim().toUpperCase();
    if (!sym || selectedSet.has(sym) || atLimit) return;
    onAddSymbol(sym);
    setQuery('');
    setDropdownOpen(false);
  };

  const isDefaultPair =
    selectedSymbols.length === 2 &&
    selectedSymbols[0] === 'SAHAS' &&
    selectedSymbols[1] === 'MSHL';

  const cardGridCols =
    comparedStocks.length <= 2
      ? 'grid-cols-1 md:grid-cols-2'
      : comparedStocks.length === 3
        ? 'grid-cols-1 md:grid-cols-3'
        : 'grid-cols-1 sm:grid-cols-2 xl:grid-cols-4';

  return (
    <div className="space-y-4">
      {/* Search & quick-add panel */}
      <section className="surface p-4 space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <input
              type="text"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value.toUpperCase());
                setDropdownOpen(true);
              }}
              onFocus={() => setDropdownOpen(true)}
              onBlur={() => setDropdownOpen(false)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  setDropdownOpen(false);
                  return;
                }
                if (e.key === 'Enter' && query.trim()) {
                  const trimmed = query.trim().toUpperCase();
                  if (availableQuarterlySet.has(trimmed)) {
                    handlePick(trimmed);
                  } else if (filteredSuggestions.length > 0) {
                    handlePick(filteredSuggestions[0].symbol);
                  } else if (!atLimit) {
                    onFetchMissing(trimmed);
                    setQuery('');
                    setDropdownOpen(false);
                  }
                }
              }}
              placeholder={atLimit ? t('compare.maxReached') : t('compare.searchPlaceholder')}
              aria-label={t('compare.searchAria')}
              disabled={atLimit}
              className="flex h-11 w-full rounded-lg border border-input bg-background pl-9 pr-10 text-sm transition-colors placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60"
            />
            {query && (
              <button
                type="button"
                aria-label={t('compare.clearSearch')}
                onMouseDown={(e) => {
                  e.preventDefault();
                  setQuery('');
                }}
                className="absolute right-0 top-0 flex h-11 w-10 items-center justify-center text-muted-foreground hover:text-foreground"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}

            {dropdownOpen && !atLimit && (
              <div className="scrollbar-thin absolute left-0 right-0 top-[calc(100%+4px)] z-50 max-h-72 overflow-y-auto rounded-lg border border-border bg-card shadow-md">
                {filteredSuggestions.length > 0 ? (
                  <div className="p-1.5 space-y-0.5">
                    {filteredSuggestions.map((s) => {
                      const sym = s.symbol.toUpperCase();
                      const already = selectedSet.has(sym);
                      const sec = getSectorStyle(s.sector ?? '', t);
                      return (
                        <button
                          key={sym}
                          type="button"
                          disabled={already}
                          onMouseDown={(e) => {
                            e.preventDefault();
                            handlePick(sym);
                          }}
                          className={cn(
                            'flex min-h-10 w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors',
                            already
                              ? 'cursor-default bg-muted/40 text-muted-foreground'
                              : 'hover:bg-muted',
                          )}
                        >
                          <div className="min-w-0">
                            <span className="font-mono font-semibold text-foreground">{sym}</span>
                            {s.company_name && (
                              <span className="ml-2 truncate text-xs text-muted-foreground">
                                {s.company_name}
                              </span>
                            )}
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <Badge variant="outline" className={cn('px-1.5 py-0 text-[11px]', sec.color)}>
                              {sec.label}
                            </Badge>
                            {already ? (
                              <span className="inline-flex items-center gap-1 text-xs text-success">
                                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                                {t('compare.alreadyAdded')}
                              </span>
                            ) : (
                              <Plus className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <p className="px-3 py-3 text-xs text-muted-foreground">{t('compare.noMatch')}</p>
                )}

                {query.trim().length >= 2 && !availableQuarterlySet.has(query.trim().toUpperCase()) && (
                  <div className="border-t border-border bg-muted/30 p-1.5">
                    <button
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault();
                        onFetchMissing(query.trim().toUpperCase());
                        setQuery('');
                        setDropdownOpen(false);
                      }}
                      className="flex min-h-10 w-full items-center gap-2 rounded-md px-3 py-2 text-left text-xs font-medium text-primary hover:bg-primary/10"
                    >
                      <Download className="h-4 w-4 shrink-0" aria-hidden="true" />
                      {t('compare.fetchMissing', { symbol: query.trim().toUpperCase() })}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center justify-between gap-2 sm:justify-end">
            <Badge variant="outline" className="font-mono text-xs">
              {t('compare.selectedCount', { n: selectedSymbols.length })}
            </Badge>
            {!isDefaultPair && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onResetDefault}
                className="h-9 gap-1.5 text-xs"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {t('compare.resetPair')}
              </Button>
            )}
          </div>
        </div>

        {/* Quick-add chips: Your Holdings & Same-Sector Peers */}
        {(heldChips.length > 0 || sameSectorPeers.length > 0) && (
          <div className="space-y-2 border-t border-border pt-3">
            {heldChips.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-xs font-medium text-muted-foreground">
                  {t('compare.yourHoldings')}:
                </span>
                {heldChips.map((sym) => {
                  const active = selectedSet.has(sym);
                  return (
                    <button
                      key={sym}
                      type="button"
                      disabled={active || atLimit}
                      onClick={() => (active ? undefined : handlePick(sym))}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-mono font-medium transition-colors',
                        active
                          ? 'border-primary/40 bg-primary/10 text-primary'
                          : atLimit
                            ? 'cursor-not-allowed border-border text-muted-foreground opacity-50'
                            : 'border-border bg-background text-foreground hover:border-primary/50 hover:bg-muted',
                      )}
                    >
                      {active ? (
                        <Check className="h-3 w-3" aria-hidden="true" />
                      ) : (
                        <Plus className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                      )}
                      {sym}
                    </button>
                  );
                })}
              </div>
            )}

            {sameSectorPeers.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-xs font-medium text-muted-foreground">
                  {primarySector
                    ? t('compare.sameSectorPeers', {
                        sector: getSectorStyle(primarySector, t).label,
                      })
                    : t('compare.sectorPeersGeneric')}
                  :
                </span>
                {sameSectorPeers.map((peer) => {
                  const sym = peer.symbol.toUpperCase();
                  return (
                    <button
                      key={sym}
                      type="button"
                      disabled={atLimit}
                      onClick={() => handlePick(sym)}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-mono font-medium transition-colors',
                        atLimit
                          ? 'cursor-not-allowed border-border text-muted-foreground opacity-50'
                          : 'border-dashed border-border bg-background text-foreground hover:border-primary/50 hover:bg-muted',
                      )}
                    >
                      <Plus className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                      {sym}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Selected Stock Summary Header Cards */}
      {comparedStocks.length > 0 && (
        <div className={cn('grid gap-3', cardGridCols)}>
          {comparedStocks.map((item, idx) => {
            const sym = item.symbol;
            const color = COMPARE_SERIES_COLORS[idx % COMPARE_SERIES_COLORS.length];
            const quarters = item.quarterly?.quarters ?? [];
            const latestQ = quarters[quarters.length - 1];
            const sectorRaw = item.quarterly?.sector || item.meta?.sector || '';
            const sectorStyle = getSectorStyle(sectorRaw, t);
            const companyName =
              item.quarterly?.company_name ||
              item.meta?.companyName ||
              allStocks.find((s) => s.symbol === sym)?.company_name ||
              '';

            const ltp = item.meta?.ltp ?? null;
            const changePct = item.meta?.changePercent ?? null;
            const high52 = item.meta?.high52w ?? null;
            const low52 = item.meta?.low52w ?? null;
            const rangePct =
              ltp != null && high52 != null && low52 != null && high52 > low52
                ? Math.max(0, Math.min(100, ((ltp - low52) / (high52 - low52)) * 100))
                : null;

            const heldShares = mySymbols?.held?.[sym];
            const avgCost = mySymbols?.avgCost?.[sym];
            const onWatchlist = !!mySymbols?.watchlist.includes(sym);
            const gainPct =
              ltp != null && ltp > 0 && avgCost != null && avgCost > 0
                ? ((ltp / avgCost - 1) * 100)
                : null;

            const isFetchingThis = isFetchingSymbol === sym;

            return (
              <article
                key={sym}
                className="surface relative overflow-hidden p-4 flex flex-col justify-between gap-3"
              >
                <div
                  aria-hidden="true"
                  className="absolute inset-x-0 top-0 h-[3px]"
                  style={{ background: color }}
                />

                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex flex-wrap items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="h-2.5 w-2.5 shrink-0 rounded-full"
                        style={{ background: color }}
                      />
                      <Link
                        to={`/quarterly?symbol=${encodeURIComponent(sym)}`}
                        title={t('compare.openQuarterly', { symbol: sym })}
                        className="font-mono text-lg font-bold text-foreground border-b border-dashed border-foreground/40 hover:border-solid hover:border-primary hover:text-primary transition-colors"
                      >
                        {sym}
                      </Link>
                      {sectorRaw && (
                        <Badge variant="outline" className={cn('px-2 py-0 text-[11px]', sectorStyle.color)}>
                          {sectorStyle.label}
                        </Badge>
                      )}
                    </div>

                    <button
                      type="button"
                      onClick={() => onRemoveSymbol(sym)}
                      aria-label={t('compare.removeAria', { symbol: sym })}
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    >
                      <X className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>

                  {companyName && (
                    <p className="mt-1 truncate text-xs text-muted-foreground" title={companyName}>
                      {companyName}
                    </p>
                  )}
                </div>

                {/* Price + % Change */}
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
                      {t('compare.ltpLabel')}
                    </span>
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="font-mono text-xl font-bold text-foreground">
                        {ltp != null && ltp > 0 ? fmtMoney(ltp, true) : '-'}
                      </span>
                      {changePct != null && (
                        <span
                          className={cn(
                            'inline-flex items-center gap-0.5 font-mono text-xs font-medium',
                            changePct > 0
                              ? 'text-success'
                              : changePct < 0
                                ? 'text-destructive'
                                : 'text-muted-foreground',
                          )}
                        >
                          {changePct > 0 ? (
                            <TrendingUp className="h-3 w-3" aria-hidden="true" />
                          ) : changePct < 0 ? (
                            <TrendingDown className="h-3 w-3" aria-hidden="true" />
                          ) : (
                            <Minus className="h-3 w-3" aria-hidden="true" />
                          )}
                          {fmtPercent(changePct, 2)}
                        </span>
                      )}
                    </div>
                  </div>

                  {latestQ && (
                    <Badge variant="secondary" className="font-mono text-[11px] font-normal">
                      {t('compare.latestQuarter', { label: latestQ.quarter_label })}
                    </Badge>
                  )}
                </div>

                {/* 52-week range position bar */}
                {high52 != null && low52 != null && high52 > 0 && (
                  <div className="space-y-1">
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                      <span>{t('compare.range52w')}</span>
                      {rangePct != null && (
                        <span className="font-mono">
                          {t('compare.pos52w', { pct: rangePct.toFixed(0) })}
                        </span>
                      )}
                    </div>
                    <div className="relative h-1.5 w-full rounded-full bg-muted">
                      {rangePct != null && (
                        <>
                          <div
                            className="h-full rounded-full opacity-35"
                            style={{ width: `${rangePct}%`, background: color }}
                          />
                          <span
                            className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-card"
                            style={{ left: `${rangePct}%`, background: color }}
                          />
                        </>
                      )}
                    </div>
                    <div className="flex items-center justify-between font-mono text-[11px] text-muted-foreground">
                      <span>{fmtMoney(low52, false)}</span>
                      <span>{fmtMoney(high52, false)}</span>
                    </div>
                  </div>
                )}

                {/* User position badge or missing-data fetch trigger */}
                <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-border/60">
                  {heldShares != null && heldShares > 0 ? (
                    <div className="flex w-full flex-wrap items-center justify-between gap-1 text-xs">
                      <Badge
                        variant="outline"
                        className="border-success/40 bg-success/10 font-normal text-success"
                      >
                        {t('compare.heldBadge', { n: fmtNumber(heldShares) })}
                      </Badge>
                      {avgCost != null && (
                        <span className="font-mono text-[11px] text-muted-foreground">
                          {t('compare.avgCostLabel')}: {fmtMoney(avgCost, true)}
                          {gainPct != null && (
                            <span
                              className={cn(
                                'ml-1.5 font-semibold',
                                gainPct > 0
                                  ? 'text-success'
                                  : gainPct < 0
                                    ? 'text-destructive'
                                    : 'text-muted-foreground',
                              )}
                            >
                              ({fmtPercent(gainPct, 1)})
                            </span>
                          )}
                        </span>
                      )}
                    </div>
                  ) : onWatchlist ? (
                    <Badge variant="outline" className="text-[11px] font-normal">
                      {t('compare.watchlistBadge')}
                    </Badge>
                  ) : null}

                  {item.loading && (
                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                      {t('compare.loadingShort')}
                    </span>
                  )}

                  {!item.loading && quarters.length === 0 && (
                    <div className="flex w-full items-center justify-between gap-2 text-xs text-muted-foreground">
                      <span>{t('compare.noQuarterlyYet')}</span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={isFetchingThis}
                        onClick={() => onFetchMissing(sym)}
                        className="h-7 px-2 text-xs gap-1"
                      >
                        {isFetchingThis ? (
                          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                        ) : (
                          <Download className="h-3 w-3" aria-hidden="true" />
                        )}
                        {t('quarterly.fetchShort')}
                      </Button>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};
