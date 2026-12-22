import type { SipNewEntry, SipSupportedFund } from "@/services/sipApi";

export const fmtUnits = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: 2 });

/** Units a holding gains from these entries: whole units where the balance follows Meroshare. */
export const unitsAdded = (units: number[], fund: Pick<SipSupportedFund, "wholeUnits">): number =>
  units.reduce((sum, u) => (Number.isFinite(u) ? sum + (fund.wholeUnits ? Math.floor(u + 1e-6) : u) : sum), 0);

export const amountOf = (e: SipNewEntry): number => (e.kind === "instalment" ? e.units * e.nav + e.charge : 0);
