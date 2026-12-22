/**
 * Portfolio Database Service
 * 
 * This service communicates with the local Python database server
 * to manage portfolio holdings and track value history over time.
 */

const API_BASE = import.meta.env.DEV
    ? '/api/portfolio-db/api'
    : 'http://localhost:5001/api';

export type TimePeriod = "1d" | "1w" | "1m" | "3m" | "6m" | "1y" | "all";

export const TIME_PERIODS: TimePeriod[] = ["1d", "1w", "1m", "3m", "6m", "1y", "all"];
export const DEFAULT_TIME_PERIOD: TimePeriod = "1y";
const VALUE_TREND_PERIOD_STORAGE_KEY = "pi.valueTrend.period";

export function isTimePeriod(value: string | null | undefined): value is TimePeriod {
    return !!value && (TIME_PERIODS as string[]).includes(value);
}

export function loadStoredTimePeriod(): TimePeriod {
    try {
        const saved = localStorage.getItem(VALUE_TREND_PERIOD_STORAGE_KEY);
        if (isTimePeriod(saved)) return saved;
    } catch {
        // Ignore storage errors
    }
    return DEFAULT_TIME_PERIOD;
}

export function saveStoredTimePeriod(period: TimePeriod): void {
    try {
        localStorage.setItem(VALUE_TREND_PERIOD_STORAGE_KEY, period);
    } catch {
        // Ignore storage errors
    }
}

export interface DBHolding {
    symbol: string;
    company: string;
    quantity: number;
    avgCost: number;
    dateAdded: string;
}

export interface CachedFundamentals {
    symbol: string;
    bookValue: number;
    eps: number;
    pe: number;
    pbv: number;
    roe: number;
    cachedAt: string; // ISO date string
}

export interface FundamentalsCache {
    [symbol: string]: CachedFundamentals;
}

export interface DBTransaction {
    type: "BUY" | "SELL" | "RIGHT" | "BONUS";
    symbol: string;
    quantity: number;
    price: number;
    date: string;
    issueId?: string;
    source?: string;
}

export interface ValueHistoryPoint {
    date: string;
    invested: number;
    value: number;
}

export interface ValueHistoryStats {
    min: number;
    max: number;
    avg: number;
    first: number;
    last: number;
    change: number;
    changePercent: number;
    dataPoints: number;
}

export interface PortfolioSummaryFromDB {
    totalInvested: number;
    currentValue: number;
    totalHoldings: number;
    gainLoss: number;
    gainLossPercent: number;
}

/**
 * Check if the database server is running
 */
export async function isServerRunning(): Promise<boolean> {
    try {
        const response = await fetch(`${API_BASE}/holdings`, {
            method: "GET",
            signal: AbortSignal.timeout(2000)
        });
        return response.ok;
    } catch {
        return false;
    }
}

/**
 * Get all holdings from the database
 */
export async function getHoldings(timeoutMs?: number): Promise<DBHolding[]> {
    const response = await fetch(`${API_BASE}/holdings`,
        timeoutMs ? { signal: AbortSignal.timeout(timeoutMs) } : undefined);
    if (!response.ok) throw new Error("Failed to fetch holdings");
    const data = await response.json();
    return data.holdings;
}

/**
 * Get portfolio value history for charts
 * @param period - Time period filter: 1d, 1w, 1m, 3m, 6m, 1y, or all
 */
export async function getValueHistory(period: TimePeriod = "all"): Promise<ValueHistoryPoint[]> {
    const response = await fetch(`${API_BASE}/value-history?period=${period}`);
    if (!response.ok) throw new Error("Failed to fetch value history");
    const data = await response.json();
    return data.history;
}

/**
 * Get value history statistics for a period
 */
export async function getValueHistoryStats(period: TimePeriod = "all"): Promise<ValueHistoryStats> {
    const response = await fetch(`${API_BASE}/value-history/stats?period=${period}`);
    if (!response.ok) throw new Error("Failed to fetch value history stats");
    return response.json();
}

/**
 * Get transaction history
 * @param period - Time period filter: 1d, 1w, 1m, 3m, 6m, 1y, or all
 */
export async function getTransactions(period: TimePeriod = "all"): Promise<DBTransaction[]> {
    const response = await fetch(`${API_BASE}/transactions?period=${period}`);
    if (!response.ok) throw new Error("Failed to fetch transactions");
    const data = await response.json();
    return data.transactions;
}

/**
 * Get portfolio summary
 */
export async function getPortfolioSummaryFromDB(): Promise<PortfolioSummaryFromDB> {
    const response = await fetch(`${API_BASE}/summary`);
    if (!response.ok) throw new Error("Failed to fetch summary");
    return response.json();
}

/**
 * Add a new stock or add to existing position
 */
export async function addStock(
    symbol: string,
    company: string,
    quantity: number,
    avgCost: number
): Promise<{ success: boolean; action: string; holdings: DBHolding[] }> {
    const response = await fetch(`${API_BASE}/holdings/add`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, company, quantity, avgCost }),
    });

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "Failed to add stock");
    }

    return response.json();
}

export interface ImportCsvDiff {
    hadPrevious: boolean;
    added: { symbol: string; quantity: number; avgCost: number }[];
    removed: { symbol: string; quantity: number }[];
    updated: { symbol: string; qtyDelta: number; newQty: number; oldAvgCost: number; newAvgCost: number }[];
    unchangedCount: number;
}

export interface ImportCsvResult {
    success: boolean;
    imported: number;
    skipped: number;
    skippedSymbols: string[];
    mode: "replace" | "merge";
    holdings: DBHolding[];
    diff?: ImportCsvDiff;
}

export interface HoldingsReconciliationRow {
    bonusHint?: { percent: number; held: number; quantity: number; bookClosure: string; listingDate: string } | null;
    symbol: string;
    quantity: number;
    csvQuantity: number | null;
    avgCost: number;
    recorded: number;
    difference: number | null;
    currentQuantity: number;
    currentAvgCost: number;
    hasSnapshot: boolean;
    willRemove: boolean;
    willAdd: boolean;
    willUpdate: boolean;
    evidence: { type: string; quantity: number; count: number; sources: string[] }[];
    evidenceFingerprint: string;
    explanation: string;
}
export interface HoldingsReconciliationPreview {
    revision: string;
    rows: HoldingsReconciliationRow[];
    skipped: number;
    skippedSymbols: string[];
    parsedCount: number;
    currentCount: number;
}

export async function previewHoldingsReconciliation(csvText: string, mode: "replace" | "merge" = "replace"): Promise<HoldingsReconciliationPreview> {
    const response = await fetch(`${API_BASE}/holdings/reconcile-csv`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ csv: csvText, mode }),
    });
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || "Failed to reconcile CSV");
    }
    return response.json();
}

export async function saveHoldingsReconciliationExplanation(input: {
    symbol: string; quantity: number; evidenceFingerprint: string; text: string;
}): Promise<void> {
    const response = await fetch(`${API_BASE}/holdings/reconciliation-explanation`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
    });
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || "Failed to save explanation");
    }
}

/**
 * Bulk-import holdings from a Meroshare CSV export (WACC Report or
 * My Purchase Source). The raw CSV text is sent to the local database server,
 * which parses it tolerantly and stores the resulting holdings.
 *
 * @param csvText Raw CSV file contents.
 * @param mode "replace" treats the CSV as the full portfolio snapshot (default);
 *             "merge" keeps existing holdings the CSV doesn't mention.
 */
export async function importHoldingsCsv(
    csvText: string,
    mode: "replace" | "merge" = "replace",
    revision?: string,
): Promise<ImportCsvResult> {
    const response = await fetch(`${API_BASE}/holdings/import-csv`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ csv: csvText, mode, revision }),
    });

    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || "Failed to import CSV");
    }

    return response.json();
}

/**
 * Sell stock (reduce or remove position)
 */
export async function sellStock(
    symbol: string,
    quantity: number,
    sellPrice?: number,
    netReceived?: number
): Promise<{ success: boolean; action: string; holdings: DBHolding[] }> {
    const response = await fetch(`${API_BASE}/holdings/sell`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, quantity, sellPrice, netReceived }),
    });

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "Failed to sell stock");
    }

    return response.json();
}

/**
 * Exercise / log allotment for right shares into portfolio holdings
 */
export async function exerciseRightShare(params: {
    symbol: string;
    quantity: number;
    issuePrice?: number;
    date?: string;
    issueId?: string;
    company?: string;
}): Promise<{ success: boolean; action?: string; holdings: DBHolding[] }> {
    const response = await fetch(`${API_BASE}/holdings/exercise-right`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
    });

    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || "Failed to exercise right share");
    }

    return response.json();
}

/**
 * Record current portfolio value (call this periodically to track history)
 */
export async function recordPortfolioValue(
    currentValue: number
): Promise<{ success: boolean; history: ValueHistoryPoint[] }> {
    const response = await fetch(`${API_BASE}/value-history/record`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ currentValue }),
    });

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "Failed to record value");
    }

    return response.json();
}

/**
 * Delete a stock completely from portfolio
 */
export async function deleteStock(symbol: string): Promise<{ success: boolean; holdings: DBHolding[] }> {
    const response = await fetch(`${API_BASE}/holdings?symbol=${symbol}`, {
        method: "DELETE",
    });

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "Failed to delete stock");
    }

    return response.json();
}

/**
 * Clean up value history (remove zeros, duplicates)
 */
export async function cleanupValueHistory(): Promise<{
    success: boolean;
    originalCount: number;
    cleanedCount: number;
    removed: number;
}> {
    const response = await fetch(`${API_BASE}/value-history/cleanup`);
    if (!response.ok) throw new Error("Failed to cleanup value history");
    return response.json();
}

/**
 * Get cached fundamentals for a symbol
 * Returns null if not cached or if cache is stale (>90 days old)
 */
export function getCachedFundamentals(symbol: string): CachedFundamentals | null {
    try {
        const cacheJson = localStorage.getItem('fundamentalsCache');
        if (!cacheJson) return null;

        const cache: FundamentalsCache = JSON.parse(cacheJson);
        const cached = cache[symbol];

        if (!cached) return null;

        // Check if cache is stale (>90 days old)
        const cachedDate = new Date(cached.cachedAt);
        const now = new Date();
        const daysDiff = (now.getTime() - cachedDate.getTime()) / (1000 * 60 * 60 * 24);

        if (daysDiff > 90) {
            return null; // Cache is stale
        }

        return cached;
    } catch {
        return null;
    }
}

/**
 * Set cached fundamentals for a symbol
 */
export function setCachedFundamentals(symbol: string, fundamentals: Omit<CachedFundamentals, 'cachedAt' | 'symbol'>): void {
    try {
        const cacheJson = localStorage.getItem('fundamentalsCache');
        const cache: FundamentalsCache = cacheJson ? JSON.parse(cacheJson) : {};

        cache[symbol] = {
            symbol,
            ...fundamentals,
            cachedAt: new Date().toISOString()
        };

        localStorage.setItem('fundamentalsCache', JSON.stringify(cache));
    } catch (error) {
        console.error('Failed to cache fundamentals:', error);
    }
}

/**
 * Get all cached fundamentals
 */
export function getAllCachedFundamentals(): FundamentalsCache {
    try {
        const cacheJson = localStorage.getItem('fundamentalsCache');
        return cacheJson ? JSON.parse(cacheJson) : {};
    } catch {
        return {};
    }
}

/**
 * Clear fundamentals cache for a specific symbol or all symbols
 */
export function clearFundamentalsCache(symbol?: string): void {
    try {
        if (!symbol) {
            // Clear all cache
            localStorage.removeItem('fundamentalsCache');
        } else {
            // Clear specific symbol
            const cacheJson = localStorage.getItem('fundamentalsCache');
            if (!cacheJson) return;

            const cache: FundamentalsCache = JSON.parse(cacheJson);
            delete cache[symbol];
            localStorage.setItem('fundamentalsCache', JSON.stringify(cache));
        }
    } catch (error) {
        console.error('Failed to clear fundamentals cache:', error);
    }
}

export interface PortfolioHealthPillar {
    name: string;
    score: number;
    description: string;
}

export interface PortfolioHealthResponse {
    overallScore: number;
    grade: string;
    pillars: {
        structure: PortfolioHealthPillar;
        fundamentals: PortfolioHealthPillar;
        valuation: PortfolioHealthPillar;
        dividend: PortfolioHealthPillar;
        volatility: PortfolioHealthPillar;
    };
    holdings: Array<{
        symbol: string;
        sector: string;
        weight: number;
        currentValue: number;
    }>;
    strengths: string[];
    warnings: string[];
    recommendations: string[];
    textSummary?: string;
    risk?: {
        volatility: number;
        marketVolatility: number;
        volatilityVsMarket: number;
        beta: number;
        maxDrawdown: number;
        weeklyVar95: number;
        riskLevel: string;
        measuredWeight: number;
    };
    calculatedAt: string;
}

/**
 * Get portfolio health score calculation
 */
export async function getPortfolioHealth(): Promise<PortfolioHealthResponse> {
    const response = await fetch(`${API_BASE}/portfolio-health`);
    if (!response.ok) throw new Error("Failed to fetch portfolio health");
    const data = await response.json();
    return data.health;
}

export interface VisitHoldingSnapshot {
    quantity: number;
    currentPrice: number;
    currentValue: number;
}

export interface VisitCheckpoint {
    timestamp: string;
    totalValue: number;
    totalInvested: number;
    holdingsCount: number;
    holdings: Record<string, VisitHoldingSnapshot>;
    seenEventIds?: string[];
}

/**
 * Load the last saved visit checkpoint from db/portfolio.json
 */
export async function getVisitCheckpoint(): Promise<VisitCheckpoint | null> {
    const response = await fetch(`${API_BASE}/visit-checkpoint`);
    if (!response.ok) throw new Error("Failed to fetch visit checkpoint");
    const data = await response.json();
    return data.checkpoint ?? null;
}

/**
 * Save the current portfolio visit checkpoint to db/portfolio.json
 */
export async function saveVisitCheckpoint(
    checkpoint: VisitCheckpoint,
    options?: { keepalive?: boolean },
): Promise<VisitCheckpoint> {
    const response = await fetch(`${API_BASE}/visit-checkpoint`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(checkpoint),
        keepalive: options?.keepalive,
    });
    if (!response.ok) throw new Error("Failed to save visit checkpoint");
    const data = await response.json();
    return data.checkpoint;
}

export interface ThesisSnapshot {
    price?: number | null;
    eps?: number | null;
    bookValue?: number | null;
    pe?: number | null;
    pb?: number | null;
    grahamNumber?: number | null;
}

export interface StockThesis {
    symbol: string;
    whyBought: string;
    keyRisks: string;
    exitRule: string;
    measurableQuestion?: string;
    filingBaseline?: { fy: string; quarter: number; parsedAt?: string; pdfFilename?: string } | null;
    filingMetric?: "netProfit" | "eps" | "revenue";
    reviewDate?: string;
    savedAt: string;
    snapshot?: ThesisSnapshot | null;
}

/**
 * Load all saved investment theses from db/portfolio.json
 */
export async function getTheses(): Promise<Record<string, StockThesis>> {
    const response = await fetch(`${API_BASE}/theses`);
    if (!response.ok) throw new Error("Failed to fetch theses");
    const data = await response.json();
    return data.theses || {};
}

/**
 * Load a single stock thesis from db/portfolio.json
 */
export async function getThesis(symbol: string): Promise<StockThesis | null> {
    const response = await fetch(`${API_BASE}/theses?symbol=${encodeURIComponent(symbol.toUpperCase())}`);
    if (!response.ok) throw new Error("Failed to fetch thesis");
    const data = await response.json();
    return data.thesis ?? null;
}

/**
 * Save or update a stock investment thesis in db/portfolio.json
 */
export async function saveThesis(thesis: Omit<StockThesis, "savedAt"> & { savedAt?: string }): Promise<StockThesis> {
    const response = await fetch(`${API_BASE}/theses`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(thesis),
    });
    if (!response.ok) throw new Error("Failed to save thesis");
    const data = await response.json();
    return data.thesis;
}

/**
 * Delete a saved investment thesis from db/portfolio.json
 */
export async function deleteThesis(symbol: string): Promise<void> {
    const response = await fetch(`${API_BASE}/theses?symbol=${encodeURIComponent(symbol.toUpperCase())}`, {
        method: "DELETE",
    });
    if (!response.ok) throw new Error("Failed to delete thesis");
}
