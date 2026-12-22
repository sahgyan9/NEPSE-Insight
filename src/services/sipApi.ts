import { useQuery } from "@tanstack/react-query";
import { translate } from "@/i18n";

// Dev: Vite proxy (same origin). Production build: the local portfolio server directly.
const BASE = import.meta.env.DEV ? "/api/portfolio-db/api" : "http://localhost:5001/api";

export type SipRowKind = "instalment" | "dividend_units" | "redemption";

export interface SipRow {
  /** Only on entries typed in on the SIP page; those can be removed there */
  id?: string;
  /** Units this entry added to the holding (0 when the balance already had them) */
  heldUnits?: number;
  date: string;
  kind: SipRowKind;
  units: number;
  /** Rupees paid (instalment) or received (redemption); 0 for dividend units */
  amount: number;
  navPaid: number | null;
  charge: number | null;
  /** Latest NAV against the NAV paid, as a fraction */
  navChange?: number;
}

/** Units credited as dividend (no cash paid) */
export interface SipDividend {
  date: string;
  units: number;
  /** Fiscal year the dividend belongs to, such as "2081/82", when the record names it */
  fiscalYear: string | null;
  /** Percent the fund declared for that fiscal year, when known */
  declaredPercent: number | null;
  valueNow: number | null;
}

export interface SipFund {
  symbol: string;
  name: string;
  totalPaid: number;
  totalRedeemed: number;
  /** Units used for the value: the demat balance when known, else the statement total */
  units: number;
  dematUnits: number | null;
  statementUnits: number;
  /** Units held that no saved entry explains. While set, profit, yearly return and average cost are null */
  missingUnits?: number | null;
  dividendUnits: number;
  /** Dividend units at the latest NAV */
  dividendValue: number | null;
  dividends: SipDividend[];
  avgCost: number | null;
  nav: number | null;
  navDate: string | null;
  navChange?: number | null;
  navChangePct?: number | null;
  value: number | null;
  gain: number | null;
  gainPct: number | null;
  /** Yearly rate that accounts for the date of every instalment (XIRR), as a fraction */
  yearlyReturn: number | null;
  instalmentCount: number;
  usualAmount: number | null;
  firstDate: string;
  lastDate: string;
  lowestNavPaid: number | null;
  highestNavPaid: number | null;
  rows: SipRow[];
}

/** A fund this page can record entries for */
export interface SipSupportedFund {
  symbol: string;
  name: string;
  /** Units in the holding now, null when there is none */
  heldUnits: number | null;
  /** The balance came from Meroshare, which drops the fraction of every credit */
  wholeUnits: boolean;
  /** Units explained by the entries saved so far */
  recordedUnits: number;
  nav: number | null;
}

export interface SipSummary {
  asOf: string;
  funds: SipFund[];
  /** Missing when the portfolio service is older than the page */
  supported?: SipSupportedFund[];
}

/** Where the figures came from; missing when typed in */
type SipOrigin = { origin?: "statement" | "meroshare" };
export type SipNewEntry = SipOrigin &
  (
    | { kind: "instalment"; date: string; units: number; nav: number; charge: number }
    | { kind: "dividend_units"; date: string; units: number; fiscalYear: string }
  );

/** What a file would add to one fund */
export interface SipFileFund {
  symbol: string;
  name: string;
  /** Entries not saved yet */
  entries: SipNewEntry[];
  /** Entries in the file that are saved already */
  already: number;
  problems: { date: string; units: number; reason: "nav" | "no_history" | "units_out" | "figures" | "unknown" }[];
  /** Units in the account by the Meroshare file; null for a statement */
  balance: number | null;
  /** False when a statement's NAVs are not those of the chosen fund; null when unknown */
  fits: boolean | null;
}

export interface SipFileReading {
  source: "statement" | "meroshare";
  funds: SipFileFund[];
}

export async function fetchSip(): Promise<SipSummary> {
  const res = await fetch(`${BASE}/sip`);
  if (!res.ok) throw new Error(translate("sip.errStatus", { status: res.status }));
  const data = await res.json();
  if (!data.sip || data.sip.error) throw new Error(data.sip?.error || translate("sip.errNoData"));
  return data.sip as SipSummary;
}

/** The balance changed after the form was opened, so the choice made in it no longer holds. */
export class SipBalanceChanged extends Error {}

/** The file itself cannot be used; code names the message "sip.file_<code>". */
export class SipFileError extends Error {
  constructor(public code: string) {
    super(code);
  }
}

async function readReply(res: Response) {
  const data = await res.json().catch(() => ({}));
  if (data.code) throw new SipFileError(data.code);
  if (res.status === 409) throw new SipBalanceChanged(data.error);
  if (!res.ok) throw new Error(data.error || translate("sip.errStatus", { status: res.status }));
  return data;
}

export async function saveSipEntries(
  fund: SipSupportedFund,
  entries: SipNewEntry[],
  countUnits: boolean | null,
  /** The entries are from Meroshare, which counts whole units */
  whole = false,
): Promise<string[]> {
  const res = await fetch(`${BASE}/sip/entries`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol: fund.symbol, entries, countUnits, shownUnits: fund.heldUnits, whole }),
  });
  return (await readReply(res)).ids;
}

export async function readSipFile(text: string, symbol: string): Promise<SipFileReading> {
  const res = await fetch(`${BASE}/sip/read-file`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, symbol }),
  });
  return readReply(res);
}

export async function removeSipEntries(ids: string[]): Promise<void> {
  await readReply(await fetch(`${BASE}/sip/entries?id=${ids.join(",")}`, { method: "DELETE" }));
}

export const useSipData = () =>
  useQuery({
    queryKey: ["sip"],
    queryFn: fetchSip,
    staleTime: 5 * 60 * 1000,
    retry: 1,
    refetchOnWindowFocus: false,
  });
