// src/types/quarterly.ts
// TypeScript types for quarterly financial report data

export type QuarterlyRaw = Record<string, number | null>;

export interface QuarterlyComputed {
  pe_ratio: number | null;
  pb_ratio: number | null;
  ps_ratio: number | null;
  eps_ttm: number | null;
  eps_reported: number | null;
  bvps: number | null;
  roe_ttm: number | null;
  roa_ttm: number | null;
  net_margin: number | null;
  asset_turnover: number | null;
  net_profit_till_qtr: number | null;
  revenue_till_qtr: number | null;
  net_profit_ttm: number | null;
  revenue_ttm: number | null;
  roe_reported: number | null;
  // Derived metrics
  graham_number?: number | null;
  earnings_yield?: number | null;
  peg_ratio?: number | null;
  debt_to_equity?: number | null;
  net_interest_margin?: number | null;
  dupont_net_margin?: number | null;
  dupont_asset_turnover?: number | null;
  dupont_equity_multiplier?: number | null;
  dupont_roe?: number | null;
  operating_profit_margin?: number | null;
  revenue_per_share?: number | null;
  qoq_profit_momentum?: number | null;
  loan_to_asset?: number | null;
  efficiency_ratio?: number | null;
  interest_coverage?: number | null;
  fixed_asset_turnover?: number | null;
  investment_yield?: number | null;
  combined_ratio?: number | null;
  gross_margin?: number | null;
  current_ratio?: number | null;
  working_capital?: number | null;
  working_capital_turnover?: number | null;
  equity_to_assets?: number | null;
  asset_coverage?: number | null;
  solvency_ratio?: number | null;
  operating_expense_ratio?: number | null;
  ebitda_ttm?: number | null;
  dso?: number | null;
  cash_flow_ratio?: number | null;
  cfo_to_ebitda?: number | null;
  cfo_to_net_profit?: number | null;
  cfo_to_revenue?: number | null;
}

export interface MetricBenchmark {
  median: number | null;
  p25: number | null;
  p75: number | null;
  best: { symbol: string; value: number } | null;
  direction: 'higher_better' | 'lower_better' | 'band';
  count: number;
}

export interface SectorBenchmarksResponse {
  sector: string;
  peer_count: number;
  metrics: Record<string, MetricBenchmark>;
}

export interface QuarterlyYoY {
  eps_ttm: number | null;
  bvps: number | null;
  net_profit_till_qtr: number | null;
  revenue_till_qtr: number | null;
  net_profit_ttm: number | null;
  revenue_ttm: number | null;
}

export interface QuarterRecord {
  symbol: string;
  sector: string;
  company_name: string;
  company_detected: boolean;
  fy: string;                   // e.g. "2082-83"
  quarter: number;              // 1, 2, 3, or 4
  quarter_label: string;        // e.g. "Q3 FY 2082/83"
  period_end_text: string | null;
  parsed_at: string;
  pdf_filename: string;
  raw: QuarterlyRaw;
  raw_keys_order?: string[];
  computed: QuarterlyComputed;
  yoy: QuarterlyYoY;
}

export interface SymbolQuarterlyData {
  symbol: string;
  sector: string | null;
  company_name: string | null;
  quarter_count: number;
  quarters: QuarterRecord[];
  last_updated: string | null;
}

export interface SymbolListItem {
  symbol: string;
  company_name: string | null;
  sector: string | null;
  quarter_count: number;
  last_updated: string | null;
}

// Upload response variants
export type UploadStatus = 'success' | 'duplicate' | 'needs_confirmation' | 'error';

export interface UploadSuccessResponse {
  status: 'success';
  message: string;
  symbol: string;
  company_name: string;
  fy: string;
  quarter: number;
  quarter_label: string;
  period_end_text: string | null;
  parsed_at: string;
  raw: QuarterlyRaw;
  computed: QuarterlyComputed;
  yoy: QuarterlyYoY;
}

export interface UploadDuplicateResponse {
  status: 'duplicate';
  message: string;
  symbol: string;
  fy: string;
  quarter: number;
  quarter_label: string;
}

export interface UploadNeedsConfirmationResponse {
  status: 'needs_confirmation';
  message: string;
  detected_company_name: string;
  detected_fy: string;
  detected_quarter: number;
  quarter_label: string;
  partial_result: Partial<QuarterRecord>;
}

export interface UploadErrorResponse {
  status: 'error';
  error: string;
}

export type UploadResponse =
  | UploadSuccessResponse
  | UploadDuplicateResponse
  | UploadNeedsConfirmationResponse
  | UploadErrorResponse;

export interface QuarterlyValuationSnapshot {
  pe_ratio: number | null;
  pb_ratio: number | null;
  eps: number | null;
  book_value: number | null;
  ltp: number | null;
  last_trade_date: string | null;
  captured_at: string | null;
  source: string | null;
}

export interface QuarterlyValuationContext {
  symbol: string;
  sector: string | null;
  sector_median_pe: number | null;
  sector_median_pb: number | null;
  sector_peer_count: number;
  snapshot: QuarterlyValuationSnapshot | null;
}

