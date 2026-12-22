/**
 * Shared sector normalization and resolution for NEPSE holdings.
 * Mirrors tools/portfolio_common.py so frontend charts and tables agree with backend analytics.
 */

const SYMBOL_SECTOR_OVERRIDES: Record<string, string> = {
  CBBL: "Microfinance",
  AVYAN: "Microfinance",
  JBLB: "Microfinance",
  SKBBL: "Microfinance",
  SNLI: "Life Insurance",
  CLI: "Life Insurance",
  HRL: "Non-Life Insurance",
  SONA: "Manufacturing",
  SHIVM: "Manufacturing",
  SAPIL: "Manufacturing",
  NTC: "Telecom",
  SHL: "Hotels",
  CSBY: "Mutual Fund",
  CSY: "Mutual Fund",
  KDBY: "Mutual Fund",
  MMF1: "Mutual Fund",
  NBF3: "Mutual Fund",
  NIBLSF: "Mutual Fund",
  NMBSBFE: "Mutual Fund",
};

/**
 * Normalize raw NEPSE/scraper sector strings into canonical sector labels.
 */
export const normalizeSector = (sector?: string | null): string => {
  if (!sector) return "Others";
  const s = sector.trim().toLowerCase();
  if (!s || s === "unknown" || s === "n/a") return "Others";
  if (s.includes("bank")) return s.includes("development") ? "Development Bank" : "Commercial Bank";
  if (s.includes("microfinance") || s.includes("laghubitta")) return "Microfinance";
  // Non-life must be tested before life: "non-life insurance" contains "life insurance".
  if (s.includes("non-life") || s.includes("non life") || s.includes("reinsurance")) return "Non-Life Insurance";
  if (s.includes("insurance")) return "Life Insurance";
  if (s.includes("hydro")) return "Hydropower";
  if (s.includes("manufactur") || s.includes("distiller") || s.includes("cement") || s.includes("paint")) {
    return "Manufacturing";
  }
  if (s.includes("hotel") || s.includes("tourism")) return "Hotels";
  if (s.includes("invest")) return "Investment";
  if (s.includes("trad") || s.includes("oil")) return "Trading";
  if (s.includes("telecom") || s.includes("phone") || s.includes("communication")) return "Telecom";
  if (s.includes("mutual") || s.includes("fund")) return "Mutual Fund";
  if (s.includes("finance")) return "Finance";
  return sector.trim().replace(/\b\w/g, (ch) => ch.toUpperCase());
};

/**
 * Resolve a holding's canonical sector using overrides, registry, and fundamentals fallback.
 */
export const resolveHoldingSector = (
  symbol: string,
  registrySector?: string | null,
  fundamentalSector?: string | null
): string => {
  const sym = symbol.trim().toUpperCase();
  const override = SYMBOL_SECTOR_OVERRIDES[sym];
  if (override) return override;

  const regNorm = normalizeSector(registrySector);
  if (regNorm !== "Others") return regNorm;

  const fundNorm = normalizeSector(fundamentalSector);
  if (fundNorm !== "Others") return fundNorm;

  return "Others";
};
