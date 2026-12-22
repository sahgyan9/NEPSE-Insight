import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CornerDownLeft, Loader2, Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { Keys } from "@/components/Kbd";
import { useT } from "@/i18n";
import { fmtMoney, fmtPercent } from "@/i18n/format";
import { jumpToSection } from "@/lib/jumpTo";
import { EVENT_OPEN_SEARCH } from "@/lib/shortcuts";
import { cn } from "@/lib/utils";
import { listQuarterlyStocks } from "@/services/quarterlyApi";
import { useMySymbols } from "@/services/sectorScreenApi";

const NEPSE_SERVER_URL = import.meta.env.DEV ? "/api/nepse-server" : "http://localhost:8002";
const POPULAR_SYMBOLS = ["NABIL", "NICA", "SBI", "UPPER", "NLIC", "CHCL", "SHIVM", "CIT"] as const;
const MAX_RESULTS = 12;

interface CatalogEntry {
  symbol: string;
  companyName: string;
  sector: string;
  ltp: number | null;
  changePct: number | null;
  quarterCount: number;
}

interface SuggestionItem extends CatalogEntry {
  isHeld: boolean;
  isWatchlist: boolean;
  isFallbackFetch?: boolean;
}

async function fetchStockCatalog(): Promise<CatalogEntry[]> {
  const map = new Map<string, CatalogEntry>();

  const [liveRes, qList] = await Promise.allSettled([
    (async () => {
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 5000);
      try {
        const res = await fetch(`${NEPSE_SERVER_URL}/api/live-market`, { signal: controller.signal });
        if (!res.ok) return null;
        return (await res.json()) as { stocks?: Record<string, Record<string, unknown>> };
      } finally {
        window.clearTimeout(timer);
      }
    })(),
    listQuarterlyStocks().catch(() => []),
  ]);

  if (liveRes.status === "fulfilled" && liveRes.value?.stocks) {
    for (const [rawSym, s] of Object.entries(liveRes.value.stocks)) {
      const sym = rawSym.trim().toUpperCase();
      if (!sym) continue;
      const ltp = Number(s?.ltp);
      const changePct = Number(s?.change_pct);
      map.set(sym, {
        symbol: sym,
        companyName: String(s?.name || "").trim(),
        sector: String(s?.sector || "").trim(),
        ltp: Number.isFinite(ltp) && ltp > 0 ? ltp : null,
        changePct: Number.isFinite(changePct) ? changePct : null,
        quarterCount: 0,
      });
    }
  }

  if (qList.status === "fulfilled" && Array.isArray(qList.value)) {
    for (const q of qList.value) {
      if (!q?.symbol) continue;
      const sym = q.symbol.trim().toUpperCase();
      const existing = map.get(sym);
      map.set(sym, {
        symbol: sym,
        companyName: existing?.companyName || String(q.company_name || "").trim(),
        sector: existing?.sector || String(q.sector || "").trim(),
        ltp: existing?.ltp ?? null,
        changePct: existing?.changePct ?? null,
        quarterCount: q.quarter_count ?? 0,
      });
    }
  }

  return Array.from(map.values()).sort((a, b) => a.symbol.localeCompare(b.symbol));
}

function matchRank(item: SuggestionItem, q: string): number {
  const sym = item.symbol;
  if (sym === q) return 0;
  if (sym.startsWith(q)) return 1;
  if (sym.includes(q)) return 2;
  const nameUpper = item.companyName.toUpperCase();
  if (nameUpper.split(/\s+/).some((w) => w.startsWith(q))) return 3;
  if (nameUpper.includes(q)) return 4;
  if (item.sector.toUpperCase().includes(q)) return 5;
  return 99;
}

export const StockSearch = () => {
  const { t } = useT();
  const navigate = useNavigate();
  const location = useLocation();
  const [isOpen, setIsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState<number>(-1);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);

  useEffect(() => {
    const open = () => setIsOpen(true);
    window.addEventListener(EVENT_OPEN_SEARCH, open);
    return () => window.removeEventListener(EVENT_OPEN_SEARCH, open);
  }, []);

  const { data: mine } = useMySymbols();
  const { data: catalog = [], isFetching } = useQuery({
    queryKey: ["stock-search-catalog"],
    queryFn: fetchStockCatalog,
    enabled: isOpen,
    staleTime: 5 * 60 * 1000,
    retry: 1,
    refetchOnWindowFocus: false,
  });

  const allItems = useMemo<SuggestionItem[]>(() => {
    const heldSet = new Set(Object.keys(mine?.held ?? {}));
    const watchSet = new Set(mine?.watchlist ?? []);
    const bySymbol = new Map<string, SuggestionItem>();

    for (const entry of catalog) {
      bySymbol.set(entry.symbol, {
        ...entry,
        isHeld: heldSet.has(entry.symbol),
        isWatchlist: watchSet.has(entry.symbol),
      });
    }

    // Ensure user's own held/watchlist symbols and popular fallbacks are always searchable
    // even if live-market or quarterly list has not loaded yet.
    const extraSymbols = [...heldSet, ...watchSet, ...(catalog.length === 0 ? POPULAR_SYMBOLS : [])];
    for (const sym of extraSymbols) {
      if (!bySymbol.has(sym)) {
        bySymbol.set(sym, {
          symbol: sym,
          companyName: "",
          sector: "",
          ltp: null,
          changePct: null,
          quarterCount: 0,
          isHeld: heldSet.has(sym),
          isWatchlist: watchSet.has(sym),
        });
      }
    }

    return Array.from(bySymbol.values());
  }, [catalog, mine]);

  const queryNorm = searchQuery.trim().toUpperCase();

  const suggestions = useMemo<SuggestionItem[]>(() => {
    if (!queryNorm) {
      const held = allItems.filter((s) => s.isHeld);
      const watch = allItems.filter((s) => !s.isHeld && s.isWatchlist);
      const used = new Set([...held, ...watch].map((s) => s.symbol));
      const popular = POPULAR_SYMBOLS
        .filter((sym) => !used.has(sym))
        .map((sym) => allItems.find((s) => s.symbol === sym))
        .filter((s): s is SuggestionItem => Boolean(s));
      return [...held, ...watch, ...popular].slice(0, MAX_RESULTS);
    }

    const ranked = allItems
      .map((item) => ({ item, rank: matchRank(item, queryNorm) }))
      .filter((x) => x.rank < 99)
      .sort((a, b) => {
        if (a.rank !== b.rank) return a.rank - b.rank;
        if (a.item.isHeld !== b.item.isHeld) return a.item.isHeld ? -1 : 1;
        if (a.item.isWatchlist !== b.item.isWatchlist) return a.item.isWatchlist ? -1 : 1;
        if ((a.item.quarterCount > 0) !== (b.item.quarterCount > 0)) {
          return a.item.quarterCount > 0 ? -1 : 1;
        }
        return a.item.symbol.localeCompare(b.item.symbol);
      })
      .slice(0, MAX_RESULTS)
      .map((x) => x.item);

    const hasExact = ranked.some((s) => s.symbol === queryNorm);
    const cleanSymbol = queryNorm.replace(/[^A-Z0-9]/g, "");
    if (!hasExact && cleanSymbol.length >= 2 && cleanSymbol.length <= 12) {
      ranked.push({
        symbol: cleanSymbol,
        companyName: "",
        sector: "",
        ltp: null,
        changePct: null,
        quarterCount: 0,
        isHeld: false,
        isWatchlist: false,
        isFallbackFetch: true,
      });
    }

    return ranked;
  }, [allItems, queryNorm]);

  // Keep the first suggestion highlighted as the user types so Enter immediately jumps to it.
  useEffect(() => {
    if (!isOpen) {
      setActiveIndex(-1);
      return;
    }
    setActiveIndex(queryNorm && suggestions.length > 0 ? 0 : -1);
  }, [isOpen, queryNorm, suggestions.length]);

  useEffect(() => {
    if (activeIndex >= 0) {
      itemRefs.current[activeIndex]?.scrollIntoView({ block: "nearest" });
    }
  }, [activeIndex]);

  const goToQuarterly = useCallback(
    (rawSymbol: string) => {
      const sym = rawSymbol.trim().toUpperCase();
      if (!sym) return;
      setIsOpen(false);
      setSearchQuery("");
      setActiveIndex(-1);

      const currentSym = new URLSearchParams(location.search).get("symbol")?.toUpperCase();
      if (location.pathname === "/quarterly" && currentSym === sym) {
        jumpToSection("details");
      } else {
        navigate(`/quarterly?symbol=${encodeURIComponent(sym)}`);
      }
    },
    [location.pathname, location.search, navigate]
  );

  const handleOpenChange = (open: boolean) => {
    setIsOpen(open);
    if (!open) {
      setSearchQuery("");
      setActiveIndex(-1);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      if (suggestions.length === 0) return;
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % suggestions.length);
      return;
    }
    if (e.key === "ArrowUp") {
      if (suggestions.length === 0) return;
      e.preventDefault();
      setActiveIndex((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1));
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (activeIndex >= 0 && suggestions[activeIndex]) {
        goToQuarterly(suggestions[activeIndex].symbol);
      } else if (suggestions.length > 0 && queryNorm) {
        goToQuarterly(suggestions[0].symbol);
      } else {
        const clean = queryNorm.replace(/[^A-Z0-9]/g, "");
        if (clean) goToQuarterly(clean);
      }
    }
  };

  return (
    <Dialog open={isOpen} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>
        <Button
          variant="outline"
          size="icon"
          className="h-11 w-11 shrink-0 lg:h-9 lg:w-9"
          aria-label={t("nav.searchOpen")}
          title={`${t("nav.searchOpen")} (/)`}
        >
          <Search className="h-4 w-4" />
        </Button>
      </DialogTrigger>

      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-lg">
        <DialogHeader className="border-b border-border px-4 py-3">
          <DialogTitle className="flex items-center gap-2 text-base">
            <Search className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>{t("nav.searchTitle")}</span>
            <Keys keys={["/"]} className="ml-auto mr-6 hidden sm:inline-flex" />
          </DialogTitle>
          <DialogDescription className="text-xs">{t("nav.searchHint")}</DialogDescription>
        </DialogHeader>

        <div className="border-b border-border p-3">
          <div className="relative flex items-center gap-2">
            <div className="relative flex-1">
              <Input
                placeholder={t("nav.searchPlaceholder")}
                aria-label={t("nav.searchPlaceholder")}
                aria-autocomplete="list"
                aria-controls="stock-search-suggestions"
                aria-activedescendant={activeIndex >= 0 ? `stock-search-option-${activeIndex}` : undefined}
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onKeyDown={handleKeyDown}
                className="h-11 pr-10 lg:h-10"
                autoFocus
              />
              {searchQuery && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="absolute right-1 top-1/2 h-8 w-8 -translate-y-1/2"
                  onClick={() => setSearchQuery("")}
                  aria-label={t("nav.searchClear")}
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
            <Button
              type="button"
              onClick={() => {
                if (activeIndex >= 0 && suggestions[activeIndex]) {
                  goToQuarterly(suggestions[activeIndex].symbol);
                } else if (suggestions.length > 0 && queryNorm) {
                  goToQuarterly(suggestions[0].symbol);
                } else {
                  const clean = queryNorm.replace(/[^A-Z0-9]/g, "");
                  if (clean) goToQuarterly(clean);
                }
              }}
              disabled={!queryNorm && activeIndex < 0}
              className="h-11 shrink-0 gap-1.5 lg:h-10"
            >
              <span>{t("nav.searchGo")}</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        </div>

        <div className="max-h-[360px] overflow-y-auto p-2" id="stock-search-suggestions" role="listbox">
          <div className="flex items-center justify-between px-2 py-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            <span>{queryNorm ? t("nav.searchMatches") : t("nav.searchYourStocks")}</span>
            {isFetching && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
          </div>

          {suggestions.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted-foreground">{t("nav.searchIntro")}</p>
          ) : (
            <div className="space-y-0.5">
              {suggestions.map((item, idx) => {
                const active = idx === activeIndex;
                return (
                  <button
                    key={`${item.symbol}-${item.isFallbackFetch ? "fetch" : "item"}`}
                    id={`stock-search-option-${idx}`}
                    ref={(el) => {
                      itemRefs.current[idx] = el;
                    }}
                    type="button"
                    role="option"
                    aria-selected={active}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => goToQuarterly(item.symbol)}
                    className={cn(
                      "flex min-h-[44px] w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left transition-colors",
                      active ? "bg-primary/10 text-foreground" : "hover:bg-muted/70"
                    )}
                  >
                    <div className="min-w-0 flex-1">
                      {item.isFallbackFetch ? (
                        <div className="flex items-center gap-2 text-sm font-medium text-primary">
                          <span className="font-mono font-bold">{item.symbol}</span>
                          <span className="truncate text-xs font-normal text-muted-foreground">
                            {t("nav.searchNoExact", { symbol: item.symbol })}
                          </span>
                        </div>
                      ) : (
                        <>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-sm font-bold text-foreground">{item.symbol}</span>
                            {item.isHeld && (
                              <Badge
                                variant="outline"
                                className="border-success/40 bg-success/10 px-1.5 py-0 text-[10px] font-normal text-success"
                              >
                                {t("nav.searchHeld")}
                              </Badge>
                            )}
                            {!item.isHeld && item.isWatchlist && (
                              <Badge variant="outline" className="px-1.5 py-0 text-[10px] font-normal">
                                {t("nav.searchWatchlist")}
                              </Badge>
                            )}
                            {item.sector && (
                              <span className="truncate text-[11px] text-muted-foreground">{item.sector}</span>
                            )}
                          </div>
                          {item.companyName && (
                            <p className="mt-0.5 truncate text-xs text-muted-foreground">{item.companyName}</p>
                          )}
                        </>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2.5">
                      {item.ltp !== null && (
                        <div className="text-right font-mono tabular-nums">
                          <div className="text-xs font-semibold text-foreground">{fmtMoney(item.ltp, true)}</div>
                          {item.changePct !== null && (
                            <div
                              className={cn(
                                "text-[11px]",
                                item.changePct > 0
                                  ? "text-profit"
                                  : item.changePct < 0
                                    ? "text-loss"
                                    : "text-muted-foreground"
                              )}
                            >
                              {fmtPercent(item.changePct, 2, true)}
                            </div>
                          )}
                        </div>
                      )}
                      {item.quarterCount > 0 && (
                        <Badge variant="secondary" className="font-mono text-[10px]">
                          {t("nav.searchQuartersShort", { n: item.quarterCount })}
                        </Badge>
                      )}
                      {active && <CornerDownLeft className="h-3.5 w-3.5 text-primary" aria-hidden="true" />}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
