// src/services/quarterlyApi.ts
// API service layer for quarterly financial report endpoints (Flask :8002)

import { translate } from '@/i18n';
import type {
  UploadResponse,
  SymbolQuarterlyData,
  SymbolListItem,
  SectorBenchmarksResponse,
  QuarterRecord,
  QuarterlyValuationContext,
} from '@/types/quarterly';

const BASE = import.meta.env.DEV
  ? '/api/nepse-server'
  : 'http://localhost:8002';

// ── Upload PDF ──────────────────────────────────────────────────────────────
export async function uploadQuarterlyPdf(
  file: File,
  opts?: {
    overrideSymbol?: string;
    overrideSector?: string;
    allowOverwrite?: boolean;
  }
): Promise<UploadResponse> {
  const form = new FormData();
  form.append('pdf', file);
  if (opts?.overrideSymbol) form.append('symbol', opts.overrideSymbol);
  if (opts?.overrideSector) form.append('sector', opts.overrideSector);
  if (opts?.allowOverwrite) form.append('overwrite', 'true');

  const res = await fetch(`${BASE}/api/quarterly/upload`, {
    method: 'POST',
    body: form,
  });

  const data = await res.json();

  // Map HTTP status to status field for uniform handling
  if (res.status === 409) return { ...data, status: 'duplicate' };
  if (res.status === 202) return { ...data, status: 'needs_confirmation' };
  if (!res.ok)           return { status: 'error', error: data.error || translate('quarterly.upFailed') };
  return data as UploadResponse;
}

// ── Fetch quarterly data ─────────────────────────────────────────────────────
export async function fetchQuarterlyData(symbol: string) {
  const res = await fetch(`${BASE}/api/quarterly/fetch/${symbol.toUpperCase()}`, {
    method: 'POST',
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.error || translate('quarterly.upFetchFailed', { symbol }));
  }
  return res.json();
}

// ── List all symbols with quarterly data ─────────────────────────────────────
export async function listQuarterlyStocks(): Promise<SymbolListItem[]> {
  const res = await fetch(`${BASE}/api/quarterly/list`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.symbols ?? [];
}

// ── Get all quarters for a symbol ────────────────────────────────────────────
export async function getQuarterlyData(symbol: string): Promise<SymbolQuarterlyData | null> {
  const res = await fetch(`${BASE}/api/quarterly/${symbol.toUpperCase()}`);
  if (!res.ok) return null;
  return res.json();
}

// ── Delete a specific quarter ─────────────────────────────────────────────────
export async function deleteQuarter(
  symbol: string,
  fy: string,
  quarter: number
): Promise<boolean> {
  // Flask route: /api/quarterly/<symbol>/<fy>/<quarter>
  // fy contains "/" which needs encoding → use dash format from DB
  const fyEncoded = encodeURIComponent(fy);
  const res = await fetch(
    `${BASE}/api/quarterly/${symbol.toUpperCase()}/${fyEncoded}/${quarter}`,
    { method: 'DELETE' }
  );
  return res.ok;
}

// ── Sector benchmarks ────────────────────────────────────────────────────────
export async function fetchQuarterlyBenchmarks(
  sector?: string
): Promise<SectorBenchmarksResponse | null> {
  try {
    const query = sector ? `?sector=${encodeURIComponent(sector)}` : '';
    const res = await fetch(`${BASE}/api/quarterly/benchmarks${query}`);
    if (!res.ok) return null;
    const raw = await res.json();
    if (raw && typeof raw === 'object' && raw.metrics && typeof raw.metrics === 'object') {
      return {
        sector: String(raw.sector || sector || ''),
        peer_count: Number(raw.peer_count ?? raw.symbol_count ?? 0),
        metrics: raw.metrics,
      };
    }
    if (raw && typeof raw === 'object' && raw.sectors && typeof raw.sectors === 'object') {
      const entries = Object.entries<any>(raw.sectors);
      const match = sector
        ? entries.find(([k]) => k.toLowerCase() === sector.toLowerCase()) ?? entries[0]
        : entries[0];
      if (match) {
        return {
          sector: match[0],
          peer_count: Number(match[1]?.symbol_count ?? 0),
          metrics: match[1]?.metrics ?? {},
        };
      }
    }
    return null;
  } catch {
    return null;
  }
}

// ── Get valuation context (sector medians + latest snapshot) ─────────────────
export async function getQuarterlyValuation(
  symbol: string
): Promise<QuarterlyValuationContext | null> {
  const cleaned = symbol.trim().toUpperCase();
  if (!cleaned) return null;

  try {
    const res = await fetch(`${BASE}/api/quarterly/valuation/${cleaned}`);
    if (!res.ok) return null;
    return (await res.json()) as QuarterlyValuationContext;
  } catch {
    return null;
  }
}

// ── Save missing NFRS cash flow / note figures ───────────────────────────────
export async function saveNfrsFields(
  symbol: string,
  fy: string,
  quarter: number,
  fields: Record<string, number | null>
): Promise<{ status: string; quarter_data?: QuarterRecord; updated_fields?: string[]; error?: string }> {
  const fyEncoded = encodeURIComponent(fy);
  const res = await fetch(
    `${BASE}/api/quarterly/${symbol.toUpperCase()}/${fyEncoded}/${quarter}/nfrs`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(fields),
    }
  );
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || translate('quarterly.nfrsSaveFail'));
  }
  return data;
}
