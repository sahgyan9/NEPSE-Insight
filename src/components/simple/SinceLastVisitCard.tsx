import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDownRight, ArrowUpRight, CalendarClock, Check, Clock, Newspaper, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { fmtDate, fmtMoney, fmtPercent } from "@/i18n/format";
import { toast } from "@/hooks/use-toast";
import type { LivePortfolioSummary, LiveStockHolding } from "@/types";
import {
  getTransactions,
  getVisitCheckpoint,
  saveVisitCheckpoint,
  type DBTransaction,
  type VisitCheckpoint,
  type VisitHoldingSnapshot,
} from "@/services/portfolioDb";
import { useNewsEvents } from "@/services/newsEventsApi";
import { cn } from "@/lib/utils";

interface Props {
  holdings: LiveStockHolding[];
  summary: LivePortfolioSummary;
  loading?: boolean;
  isPreview?: boolean;
  noticesAnchor?: string;
}

const SESSION_BASELINE_KEY = "pi.visitSessionBaseline";
const SESSION_CAUGHT_UP_KEY = "pi.visitSessionCaughtUp";
const SESSION_MAX_AGE_MS = 6 * 60 * 60 * 1000;

interface StoredSessionVisit {
  date: string;
  startedAt: number;
  checkpoint: VisitCheckpoint;
}

const toLocalDateStr = (d: Date): string => {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
};

const clearSessionVisit = () => {
  try {
    sessionStorage.removeItem(SESSION_BASELINE_KEY);
    sessionStorage.removeItem(SESSION_CAUGHT_UP_KEY);
  } catch {
    // Ignore storage errors
  }
};

const loadSessionVisit = (): { baseline: VisitCheckpoint | null; caughtUp: boolean } => {
  try {
    const today = toLocalDateStr(new Date());
    const caughtRaw = sessionStorage.getItem(SESSION_CAUGHT_UP_KEY);
    if (caughtRaw) {
      const parsed = JSON.parse(caughtRaw) as { date?: string; startedAt?: number };
      if (parsed.date === today && typeof parsed.startedAt === "number" && Date.now() - parsed.startedAt <= SESSION_MAX_AGE_MS) {
        return { baseline: null, caughtUp: true };
      }
      clearSessionVisit();
      return { baseline: null, caughtUp: false };
    }

    const raw = sessionStorage.getItem(SESSION_BASELINE_KEY);
    if (!raw) return { baseline: null, caughtUp: false };
    const parsed = JSON.parse(raw) as Partial<StoredSessionVisit>;
    if (
      parsed.date === today &&
      typeof parsed.startedAt === "number" &&
      Date.now() - parsed.startedAt <= SESSION_MAX_AGE_MS &&
      parsed.checkpoint
    ) {
      return { baseline: parsed.checkpoint, caughtUp: false };
    }
    clearSessionVisit();
  } catch {
    clearSessionVisit();
  }
  return { baseline: null, caughtUp: false };
};

const saveSessionBaseline = (checkpoint: VisitCheckpoint) => {
  try {
    const payload: StoredSessionVisit = {
      date: toLocalDateStr(new Date()),
      startedAt: Date.now(),
      checkpoint,
    };
    sessionStorage.setItem(SESSION_BASELINE_KEY, JSON.stringify(payload));
    sessionStorage.removeItem(SESSION_CAUGHT_UP_KEY);
  } catch {
    // Ignore storage errors
  }
};

const markSessionCaughtUp = () => {
  try {
    sessionStorage.setItem(
      SESSION_CAUGHT_UP_KEY,
      JSON.stringify({ date: toLocalDateStr(new Date()), startedAt: Date.now() }),
    );
  } catch {
    // Ignore storage errors
  }
};

const isTxnAfterCheckpoint = (txDateRaw: string | undefined, cpTimestamp: string): boolean => {
  const raw = (txDateRaw || "").trim();
  if (!raw) return false;
  const cpMs = Date.parse(cpTimestamp);
  if (Number.isNaN(cpMs)) return false;

  // Date-only entries ("YYYY-MM-DD") have no time component: count them only when
  // their calendar date is strictly after the checkpoint's local date so same-day
  // entries already acknowledged do not reappear on every subsequent visit.
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    return raw > toLocalDateStr(new Date(cpMs));
  }

  // portfolio_db.py stores local timestamps as "YYYY-MM-DD HH:MM:SS" (no TZ offset).
  const normalized = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(raw) ? raw.replace(" ", "T") : raw;
  const txMs = Date.parse(normalized);
  if (Number.isNaN(txMs)) return false;
  return txMs > cpMs;
};

const fmtSignedMoney = (v: number): string =>
  `${Math.round(v) >= 0 ? "+" : "-"}${fmtMoney(Math.abs(v))}`;

/** A price that came from the live feed, now or last time. Backup prices can be months old. */
const hasRealPrice = (h: LiveStockHolding): boolean =>
  h.currentPrice > 0 && (h.priceSource === "live" || h.priceSource === "cached");

const buildCheckpoint = (
  holdings: LiveStockHolding[],
  summary: LivePortfolioSummary,
  seenEventIds: string[],
  prevCheckpoint?: VisitCheckpoint | null,
): VisitCheckpoint => {
  const prevMap = new Map<string, VisitHoldingSnapshot>();
  for (const [sym, snap] of Object.entries(prevCheckpoint?.holdings ?? {})) {
    prevMap.set(sym.toUpperCase(), snap);
  }

  const map: VisitCheckpoint["holdings"] = {};
  let totalValue = 0;
  for (const h of holdings) {
    const prev = prevMap.get(h.scrip.toUpperCase());
    // Keep the checkpoint's own price when this visit only has a backup price, so a
    // stale number is never saved and compared against next time.
    const effectivePrice =
      !hasRealPrice(h) && prev && prev.currentPrice > 0 ? prev.currentPrice : h.currentPrice;
    const effectiveValue = h.quantity * effectivePrice;
    totalValue += effectiveValue;
    map[h.scrip] = {
      quantity: h.quantity,
      currentPrice: effectivePrice,
      currentValue: effectiveValue,
    };
  }
  return {
    timestamp: new Date().toISOString(),
    totalValue: Math.round((totalValue || summary.currentValue) * 100) / 100,
    totalInvested: Math.round(summary.totalInvested * 100) / 100,
    holdingsCount: holdings.length,
    holdings: map,
    seenEventIds,
  };
};

/**
 * Compares the current portfolio against the last saved visit checkpoint in db/portfolio.json.
 * Pins the comparison baseline in sessionStorage for the current tab session while quietly
 * advancing db/portfolio.json so the next visit reflects this session instead of staying stuck.
 */
export const SinceLastVisitCard = ({ holdings, summary, loading, isPreview, noticesAnchor }: Props) => {
  const { t } = useT();
  const [checkpoint, setCheckpoint] = useState<VisitCheckpoint | null>(null);
  const [checkpointLoaded, setCheckpointLoaded] = useState(false);
  const [transactions, setTransactions] = useState<DBTransaction[]>([]);
  const [acknowledged, setAcknowledged] = useState(false);
  const [saving, setSaving] = useState(false);
  const initializedRef = useRef(false);
  const baselineSavedRef = useRef(false);
  const autoSavedRef = useRef(false);

  const symbols = useMemo(() => holdings.map((h) => h.scrip).sort(), [holdings]);
  const { data: newsData, isLoading: newsLoading } = useNewsEvents(symbols, symbols.length > 0 && !isPreview);

  const allEventIds = useMemo(() => {
    const ids = new Set<string>();
    for (const ev of newsData?.events ?? []) ids.add(`${ev.id}-${ev.symbol}`);
    for (const ev of newsData?.upcoming ?? []) ids.add(`${ev.symbol}-${ev.action_kind}-${ev.action_date}`);
    return Array.from(ids);
  }, [newsData]);

  const hasReliablePrices = useMemo(
    () =>
      holdings.length > 0 &&
      holdings.every((h) => h.currentPrice > 0) &&
      holdings.some((h) => h.priceSource === "live" || h.priceSource === "cached"),
    [holdings],
  );

  useEffect(() => {
    if (loading || isPreview || holdings.length === 0 || initializedRef.current) return;
    initializedRef.current = true;

    const sessionState = loadSessionVisit();
    if (sessionState.caughtUp) {
      setAcknowledged(true);
      setCheckpointLoaded(true);
      return;
    }
    if (sessionState.baseline) {
      setCheckpoint(sessionState.baseline);
      setCheckpointLoaded(true);
      return;
    }

    let cancelled = false;
    (async () => {
      try {
        const cp = await getVisitCheckpoint();
        if (cancelled) return;
        if (cp) saveSessionBaseline(cp);
        setCheckpoint(cp);
        setCheckpointLoaded(true);
      } catch {
        // Non-critical card; ignore if server is momentarily unavailable.
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [loading, isPreview, holdings.length]);

  // Keep recent transactions in sync when holdings/portfolio change on the page.
  useEffect(() => {
    if (loading || isPreview || holdings.length === 0) return;
    let cancelled = false;
    getTransactions("all")
      .then((txns) => {
        if (!cancelled) setTransactions(txns);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [loading, isPreview, holdings.length, summary.totalInvested]);

  // First visit with checkpoint support: save baseline silently once live prices and news settle.
  useEffect(() => {
    if (
      !checkpointLoaded ||
      checkpoint !== null ||
      acknowledged ||
      loading ||
      isPreview ||
      !hasReliablePrices ||
      newsLoading ||
      baselineSavedRef.current
    ) {
      return;
    }
    baselineSavedRef.current = true;
    const seenIds = newsData ? allEventIds : [];
    saveVisitCheckpoint(buildCheckpoint(holdings, summary, seenIds))
      .then(() => {
        markSessionCaughtUp();
      })
      .catch(() => {});
  }, [checkpointLoaded, checkpoint, acknowledged, loading, isPreview, hasReliablePrices, holdings, summary, newsLoading, newsData, allEventIds]);

  const persistNextVisitCheckpoint = useCallback(
    (keepalive = false) => {
      if (autoSavedRef.current || !checkpoint || acknowledged || loading || isPreview || newsLoading || !hasReliablePrices) {
        return;
      }
      autoSavedRef.current = true;
      const seenIds = newsData ? allEventIds : (checkpoint.seenEventIds ?? []);
      saveVisitCheckpoint(buildCheckpoint(holdings, summary, seenIds, checkpoint), { keepalive }).catch(() => {
        autoSavedRef.current = false;
      });
    },
    [checkpoint, acknowledged, loading, isPreview, newsLoading, hasReliablePrices, newsData, allEventIds, holdings, summary],
  );

  // Quietly advance the DB checkpoint after 5s of viewing (or when leaving the tab) so the
  // next session compares against this visit, while sessionStorage keeps this session stable.
  useEffect(() => {
    if (!checkpointLoaded || !checkpoint || acknowledged || loading || isPreview || newsLoading || !hasReliablePrices || autoSavedRef.current) {
      return;
    }
    const timer = window.setTimeout(() => persistNextVisitCheckpoint(false), 5000);
    const onPageHide = () => persistNextVisitCheckpoint(true);
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") persistNextVisitCheckpoint(true);
    };
    window.addEventListener("pagehide", onPageHide);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pagehide", onPageHide);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [checkpointLoaded, checkpoint, acknowledged, loading, isPreview, newsLoading, hasReliablePrices, persistNextVisitCheckpoint]);

  const diff = useMemo(() => {
    if (!checkpoint) return null;

    const holdingMap = new Map<string, LiveStockHolding>();
    for (const h of holdings) {
      holdingMap.set(h.scrip.toUpperCase(), h);
    }
    const prevMap = new Map<string, VisitHoldingSnapshot>();
    for (const [sym, snap] of Object.entries(checkpoint.holdings ?? {})) {
      prevMap.set(sym.toUpperCase(), snap);
    }

    const allSymbols = new Set<string>([
      ...Array.from(holdingMap.keys()),
      ...Array.from(prevMap.keys()),
    ]);

    let marketDelta = 0;
    let tradeFlow = 0;
    let comparableCurrentTotal = 0;

    for (const sym of allSymbols) {
      const curr = holdingMap.get(sym);
      const prev = prevMap.get(sym);
      const currQty = curr?.quantity ?? 0;
      const prevQty = prev?.quantity ?? 0;
      const prevPrice = prev?.currentPrice ?? 0;
      // If a quote is missing or only a backup price exists, carry forward the checkpoint
      // price in the diff so a quote gap is not misreported as a price move.
      const currPrice = !curr ? 0 : !hasRealPrice(curr) && prevPrice > 0 ? prevPrice : curr.currentPrice;
      const currVal = currQty * currPrice;
      const prevVal = prev ? prev.currentValue || prevQty * prevPrice : 0;

      comparableCurrentTotal += currVal;

      if (currQty > 0 && prevQty > 0 && currPrice > 0 && prevPrice > 0) {
        const sharedQty = Math.min(currQty, prevQty);
        const priceMove = sharedQty * (currPrice - prevPrice);
        marketDelta += priceMove;
        tradeFlow += currVal - prevVal - priceMove;
      } else {
        tradeFlow += currVal - prevVal;
      }
    }

    const totalDelta = comparableCurrentTotal - checkpoint.totalValue;
    const recentTxns = transactions.filter((tx) => isTxnAfterCheckpoint(tx.date, checkpoint.timestamp));

    // Find biggest % price move among holdings that existed in the previous checkpoint
    let topMover: { symbol: string; pct: number; priceAdjusted: boolean } | null = null;
    for (const h of holdings) {
      const prev = prevMap.get(h.scrip.toUpperCase());
      if (!prev || prev.currentPrice <= 0 || !hasRealPrice(h)) continue;
      const pct = ((h.currentPrice - prev.currentPrice) / prev.currentPrice) * 100;
      if (Math.abs(pct) >= 2 && (!topMover || Math.abs(pct) > Math.abs(topMover.pct))) {
        topMover = { symbol: h.scrip, pct, priceAdjusted: false };
      }
    }

    if (topMover && topMover.pct < 0) {
      const moverSym = topMover.symbol.toUpperCase();
      const cpLocalDate = toLocalDateStr(new Date(checkpoint.timestamp));
      topMover.priceAdjusted = (newsData?.events ?? []).some((ev) => {
        if (ev.symbol.toUpperCase() !== moverSym) return false;
        const evDate = (ev.action_date || ev.date || "").slice(0, 10);
        if (!evDate || evDate < cpLocalDate) return false;
        return ev.event_type === "price_adjustment" || ev.event_type === "book_closure";
      });
    }

    const seenSet = new Set(checkpoint.seenEventIds ?? []);
    const seenEventKeys = new Set<string>();
    let newEventsCount = 0;
    for (const ev of newsData?.events ?? []) {
      if (ev.is_roundup && ev.fields?.popularity_list !== true) continue;
      const key = `${ev.id}-${ev.symbol}`;
      if (seenEventKeys.has(key)) continue;
      seenEventKeys.add(key);
      if (!seenSet.has(key)) newEventsCount++;
    }

    const seenUpcomingKeys = new Set<string>();
    let upcomingCount = 0;
    for (const ev of newsData?.upcoming ?? []) {
      const key = `${ev.symbol}-${ev.action_kind}-${ev.action_date}`;
      if (seenUpcomingKeys.has(key)) continue;
      seenUpcomingKeys.add(key);
      if (!seenSet.has(key)) upcomingCount++;
    }

    const showValueLine = Math.abs(totalDelta) >= 100 || Math.abs(tradeFlow) >= 100;
    const hasMeaningfulChange =
      showValueLine ||
      recentTxns.length > 0 ||
      topMover !== null ||
      newEventsCount > 0 ||
      upcomingCount > 0;

    return {
      totalDelta,
      tradeFlow,
      marketDelta,
      showValueLine,
      recentTxnsCount: recentTxns.length,
      topMover,
      newEventsCount,
      upcomingCount,
      hasMeaningfulChange,
    };
  }, [checkpoint, holdings, transactions, newsData]);

  const handleAcknowledge = async () => {
    setSaving(true);
    const seenIds = newsData ? allEventIds : (checkpoint?.seenEventIds ?? []);
    try {
      const saved = await saveVisitCheckpoint(buildCheckpoint(holdings, summary, seenIds, checkpoint));
      autoSavedRef.current = true;
      saveSessionBaseline(saved);
      markSessionCaughtUp();
      setCheckpoint(saved);
      setAcknowledged(true);
    } catch (err) {
      console.error("[SinceLastVisitCard] Failed to save visit checkpoint:", err);
      toast({
        title: t("simple.sinceSaveFailed"),
        variant: "destructive",
      });
    } finally {
      setSaving(false);
    }
  };

  if (isPreview || acknowledged || !checkpoint || !diff) return null;

  const sinceDate = fmtDate(checkpoint.timestamp);
  const valueUp = diff.totalDelta >= 0;
  const ValueIcon = valueUp ? ArrowUpRight : ArrowDownRight;

  return (
    <section
      aria-label={t("simple.sinceTitle")}
      className="surface space-y-3 p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Clock className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-foreground">
            {t("simple.sinceTitle")} <span className="font-normal text-muted-foreground">({sinceDate})</span>
          </h2>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={handleAcknowledge}
          disabled={saving}
          className="h-8 gap-1.5 px-2.5 text-xs text-muted-foreground hover:text-foreground"
        >
          {saving ? <RefreshCw className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <Check className="h-3.5 w-3.5" aria-hidden="true" />}
          {t("simple.sinceCaughtUp")}
        </Button>
      </div>

      {!diff.hasMeaningfulChange ? (
        <p className="text-sm leading-relaxed text-muted-foreground">{t("simple.sinceQuiet")}</p>
      ) : (
        <ul className="space-y-2 text-sm leading-relaxed">
          {diff.showValueLine && (
            <li className="flex items-start gap-2">
              <ValueIcon
                className={cn("mt-0.5 h-4 w-4 shrink-0", valueUp ? "text-success" : "text-destructive")}
                aria-hidden="true"
              />
              <span>
                {t(valueUp ? "simple.sinceValueUp" : "simple.sinceValueDown", {
                  amount: fmtMoney(Math.abs(diff.totalDelta)),
                })}
                {Math.abs(diff.tradeFlow) >= 100 && (
                  <span className="text-muted-foreground">
                    {" "}
                    {t("simple.sinceSplitNote", {
                      market: fmtSignedMoney(diff.marketDelta),
                      added: fmtSignedMoney(diff.tradeFlow),
                    })}
                  </span>
                )}
              </span>
            </li>
          )}

          {diff.topMover && (
            <li className="flex items-start gap-2">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary" aria-hidden="true" />
              <span>
                {t(diff.topMover.pct >= 0 ? "simple.sinceMoverUp" : "simple.sinceMoverDown", {
                  symbol: diff.topMover.symbol,
                  percent: fmtPercent(Math.abs(diff.topMover.pct), 1, false),
                })}
                {diff.topMover.priceAdjusted && (
                  <span className="text-muted-foreground"> {t("simple.sinceMoverAdjusted")}</span>
                )}{" "}
                <Link to={`/quarterly?symbol=${diff.topMover.symbol}`} className="font-medium text-primary hover:underline">
                  {t("simple.sinceInspect")}
                </Link>
              </span>
            </li>
          )}

          {diff.recentTxnsCount > 0 && (
            <li className="flex items-start gap-2">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary" aria-hidden="true" />
              <span>{t("simple.sinceTxns", { count: diff.recentTxnsCount })}</span>
            </li>
          )}

          {diff.newEventsCount > 0 && (
            <li className="flex items-start gap-2">
              <Newspaper className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              <span>
                {t("simple.sinceNotices", { count: diff.newEventsCount })}
                {noticesAnchor && (
                  <>
                    {" "}
                    <a href={noticesAnchor} className="font-medium text-primary hover:underline">
                      {t("simple.sinceViewNotices")}
                    </a>
                  </>
                )}
              </span>
            </li>
          )}

          {diff.upcomingCount > 0 && (
            <li className="flex items-start gap-2">
              <CalendarClock className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
              <span>
                {t("simple.sinceUpcoming", { count: diff.upcomingCount })}{" "}
                <Link to="/dividends" className="font-medium text-primary hover:underline">
                  {t("nav.dividends")}
                </Link>
              </span>
            </li>
          )}
        </ul>
      )}
    </section>
  );
};
