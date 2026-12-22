/**
 * Absolute return attribution calculations for portfolio holdings and sectors.
 * Decomposes total unrealized price return on cost: Sum(w_i * r_i) = TotalGain / TotalCost.
 */
import type { StockHolding } from "@/data/portfolioData";

export interface HoldingAttribution {
  scrip: string;
  fullName: string;
  sector: string;
  quantity: number;
  waccRate: number;
  currentPrice: number;
  totalCost: number;
  currentValue: number;
  gainLoss: number;
  /** Holding return relative to cost basis (%) */
  returnPercent: number;
  /** Share of current portfolio market value (%) */
  moneyAllocation: number;
  /** Share of portfolio cost basis w_i (%) */
  costWeight: number;
  /** Absolute return contribution w_i * r_i in percentage points (%) */
  returnContribution: number;
  /** Share of total portfolio net gain/loss (%) */
  shareOfReturn: number;
}

export interface SectorHoldingSummary {
  scrip: string;
  fullName: string;
  currentValue: number;
  totalCost: number;
  returnPercent: number;
  returnContribution: number;
}

export interface SectorAttribution {
  sector: string;
  holdingsCount: number;
  holdings: SectorHoldingSummary[];
  totalCost: number;
  currentValue: number;
  gainLoss: number;
  /** Share of current portfolio market value (%) */
  moneyAllocation: number;
  /** Share of portfolio cost basis w_i (%) */
  costWeight: number;
  /** Sector unrealized return relative to sector cost basis (%) */
  returnPercent: number;
  /** Absolute return contribution w_i * r_i in percentage points (%) */
  returnContribution: number;
  /** Share of total portfolio net gain/loss (%) */
  shareOfReturn: number;
}

export interface PortfolioAttribution {
  holdings: HoldingAttribution[];
  sectors: SectorAttribution[];
  totalCost: number;
  totalValue: number;
  totalGainLoss: number;
  totalReturnPercent: number;
}

/**
 * Compute absolute return attribution across holdings and sectors from live portfolio holdings.
 */
export const computeReturnAttribution = (holdings: StockHolding[]): PortfolioAttribution => {
  const totalCost = holdings.reduce((sum, h) => sum + (Number.isFinite(h.totalCost) ? h.totalCost : 0), 0);
  const totalValue = holdings.reduce((sum, h) => sum + (Number.isFinite(h.currentValue) ? h.currentValue : 0), 0);
  const totalGainLoss = totalValue - totalCost;
  const totalReturnPercent = totalCost > 0 ? (totalGainLoss / totalCost) * 100 : 0;

  const pct = (num: number, den: number): number => (den !== 0 ? (num / den) * 100 : 0);

  const holdingRows: HoldingAttribution[] = holdings.map((h) => {
    const cost = Number.isFinite(h.totalCost) ? h.totalCost : 0;
    const val = Number.isFinite(h.currentValue) ? h.currentValue : 0;
    const gain = val - cost;
    return {
      scrip: h.scrip,
      fullName: h.fullName,
      sector: h.sector || "Others",
      quantity: h.quantity,
      waccRate: h.waccRate,
      currentPrice: h.currentPrice,
      totalCost: cost,
      currentValue: val,
      gainLoss: gain,
      returnPercent: pct(gain, cost > 0 ? cost : 0),
      moneyAllocation: pct(val, totalValue > 0 ? totalValue : 0),
      costWeight: pct(cost, totalCost > 0 ? totalCost : 0),
      returnContribution: pct(gain, totalCost > 0 ? totalCost : 0),
      shareOfReturn: pct(gain, totalGainLoss),
    };
  });

  const sectorMap = new Map<
    string,
    { sector: string; holdings: SectorHoldingSummary[]; totalCost: number; currentValue: number; gainLoss: number }
  >();

  for (const row of holdingRows) {
    const summary: SectorHoldingSummary = {
      scrip: row.scrip,
      fullName: row.fullName,
      currentValue: row.currentValue,
      totalCost: row.totalCost,
      returnPercent: row.returnPercent,
      returnContribution: row.returnContribution,
    };
    const existing = sectorMap.get(row.sector);
    if (existing) {
      existing.holdings.push(summary);
      existing.totalCost += row.totalCost;
      existing.currentValue += row.currentValue;
      existing.gainLoss += row.gainLoss;
    } else {
      sectorMap.set(row.sector, {
        sector: row.sector,
        holdings: [summary],
        totalCost: row.totalCost,
        currentValue: row.currentValue,
        gainLoss: row.gainLoss,
      });
    }
  }

  const sectorRows: SectorAttribution[] = Array.from(sectorMap.values()).map((s) => ({
    sector: s.sector,
    holdingsCount: s.holdings.length,
    holdings: [...s.holdings].sort((a, b) => b.returnContribution - a.returnContribution),
    totalCost: s.totalCost,
    currentValue: s.currentValue,
    gainLoss: s.gainLoss,
    moneyAllocation: pct(s.currentValue, totalValue > 0 ? totalValue : 0),
    costWeight: pct(s.totalCost, totalCost > 0 ? totalCost : 0),
    returnPercent: pct(s.gainLoss, s.totalCost > 0 ? s.totalCost : 0),
    returnContribution: pct(s.gainLoss, totalCost > 0 ? totalCost : 0),
    shareOfReturn: pct(s.gainLoss, totalGainLoss),
  }));

  holdingRows.sort((a, b) => b.returnContribution - a.returnContribution);
  sectorRows.sort((a, b) => b.returnContribution - a.returnContribution);

  return {
    holdings: holdingRows,
    sectors: sectorRows,
    totalCost,
    totalValue,
    totalGainLoss,
    totalReturnPercent,
  };
};
