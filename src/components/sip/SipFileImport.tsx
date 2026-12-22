import { useRef, useState } from "react";
import { FileText, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { SipBalanceChoice } from "@/components/sip/SipBalanceChoice";
import { amountOf, fmtUnits, unitsAdded } from "@/components/sip/sipFormat";
import { fmtDate, fmtMoney } from "@/i18n/format";
import { useT } from "@/i18n";
import {
  readSipFile,
  saveSipEntries,
  SipBalanceChanged,
  SipFileError,
  type SipFileFund,
  type SipFileReading,
  type SipSupportedFund,
} from "@/services/sipApi";

const MAX_BYTES = 2_000_000;

interface Props {
  funds: SipSupportedFund[];
  /** Fund chosen in the form. A statement does not name its fund; a Meroshare file does. */
  symbol: string;
  saving: boolean;
  setSaving: (saving: boolean) => void;
  onSaved: (ids: string[]) => void;
  onChanged: () => void;
}

/**
 * Whether the units are new to the holding, when the file settles it: Meroshare's own balance
 * either equals what is held already, or equals it once these units are added.
 */
const settledBy = (found: SipFileFund, fund: SipSupportedFund): boolean | null => {
  if (fund.heldUnits === null || found.balance === null) return null;
  if (Math.abs(found.balance - fund.heldUnits) < 0.01) return false;
  const after = fund.heldUnits + unitsAdded(found.entries.map((e) => e.units), fund);
  return Math.abs(found.balance - after) < 0.01 ? true : null;
};

const Warning = ({ children }: { children: string }) => (
  <p className="flex items-start gap-1.5 text-sm text-warning">
    <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
    {children}
  </p>
);

/** Adds SIP entries from a fund's SIP statement or from Meroshare's transaction history. */
export const SipFileImport = ({ funds, symbol, saving, setSaving, onSaved, onChanged }: Props) => {
  const { t } = useT();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<{ name: string; text: string } | null>(null);
  const [reading, setReading] = useState<SipFileReading | null>(null);
  const [readFor, setReadFor] = useState("");
  const [busy, setBusy] = useState(false);
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);

  const read = async (next: { name: string; text: string }) => {
    setBusy(true);
    setError(null);
    setReading(null);
    setChoices({});
    setFile(next);
    try {
      setReading(await readSipFile(next.text, symbol));
      setReadFor(symbol);
    } catch (e) {
      setError(e instanceof SipFileError ? t(`sip.file_${e.code}`) : t("sip.fileFailed", { reason: (e as Error).message }));
    } finally {
      setBusy(false);
    }
  };

  const pick = async (picked: File | undefined) => {
    if (!picked) return;
    if (picked.size > MAX_BYTES) {
      setReading(null);
      setError(t("sip.file_too_big"));
      return;
    }
    await read({ name: picked.name, text: await picked.text() });
    if (input.current) input.current.value = ""; // so the same file can be chosen again
  };

  // A statement read for one fund says nothing about the fund chosen since
  const stale = reading?.source === "statement" && readFor !== symbol;
  const shown = (reading?.funds ?? []).flatMap((found) => {
    const fund = funds.find((f) => f.symbol === found.symbol);
    if (!fund) return [];
    const settled = settledBy(found, fund);
    return [{ found, fund, settled, countUnits: choices[found.symbol] ?? settled }];
  });
  const toSave = shown.filter((s) => s.found.entries.length > 0 && s.found.fits !== false);
  const total = toSave.reduce((n, s) => n + s.found.entries.length, 0);

  const save = async () => {
    if (toSave.some((s) => s.fund.heldUnits !== null && s.countUnits === null)) {
      setError(t("sip.addErrBalance"));
      return;
    }
    setSaving(true);
    setError(null);
    const ids: string[] = [];
    try {
      for (const { found, fund, countUnits } of toSave) {
        ids.push(...(await saveSipEntries(fund, found.entries, countUnits, reading?.source === "meroshare")));
      }
      setReading(null);
      setFile(null);
      onSaved(ids);
    } catch (e) {
      setError(e instanceof SipBalanceChanged ? t("sip.addErrChanged") : t("sip.addErrSave", { reason: (e as Error).message }));
      onChanged();
      if (file) {
        // Funds saved before the failure now read as already saved
        readSipFile(file.text, symbol).then(setReading, () => setReading(null));
      }
    } finally {
      setSaving(false);
    }
  };

  const dates = (found: SipFileFund, reasons: string[]) =>
    found.problems
      .filter((p) => reasons.includes(p.reason))
      .map((p) => `${fmtDate(p.date)} (${fmtUnits(p.units)})`)
      .join(", ");

  return (
    <div className="space-y-4">
      <div className="space-y-2 text-sm leading-relaxed">
        <p>
          <span className="font-medium">{t("sip.fileStatement")}</span>{" "}
          <span className="text-muted-foreground">{t("sip.fileStatementNote")}</span>
        </p>
        <p>
          <span className="font-medium">{t("sip.fileMeroshare")}</span>{" "}
          <span className="text-muted-foreground">{t("sip.fileMeroshareNote")}</span>
        </p>
      </div>

      <input
        ref={input}
        type="file"
        accept=".csv,text/csv"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(e) => pick(e.target.files?.[0])}
      />
      <Button
        type="button"
        variant={total > 0 && !stale ? "outline" : "default"}
        className="h-11 w-full"
        disabled={busy || saving}
        onClick={() => input.current?.click()}
      >
        <FileText className="mr-2 h-4 w-4" aria-hidden="true" />
        {t(busy ? "sip.fileReading" : file ? "sip.fileAnother" : "sip.fileChoose")}
      </Button>
      {file && <p className="truncate text-xs text-muted-foreground">{file.name}</p>}

      <div aria-live="polite" className="space-y-4">
        {stale && file && (
          <Button type="button" variant="outline" className="h-11 w-full" onClick={() => read(file)}>
            {t("sip.fileReadAgain")}
          </Button>
        )}

        {!stale &&
          shown.map(({ found, fund, settled, countUnits }) => {
            const instalments = found.entries.filter((e) => e.kind === "instalment");
            const dividends = found.entries.filter((e) => e.kind === "dividend_units");
            const paid = instalments.reduce((sum, e) => sum + amountOf(e), 0);
            const unknown = dates(found, ["nav", "no_history"]);
            const unread = dates(found, ["figures", "unknown"]);
            const out = dates(found, ["units_out"]);
            return (
              <section key={found.symbol} className="space-y-3 rounded-md border border-border p-3">
                <div className="text-sm leading-relaxed">
                  <h3 className="font-semibold">{found.name}</h3>
                  {instalments.length > 0 && (
                    <p>{t("sip.fileInstalments", { count: instalments.length, amount: fmtMoney(paid) })}</p>
                  )}
                  {dividends.length > 0 && (
                    <p>{t("sip.monthDividend", { units: fmtUnits(dividends.reduce((n, e) => n + e.units, 0)) })}</p>
                  )}
                  {found.entries.length === 0 && <p>{t("sip.fileNothingNew")}</p>}
                  {found.already > 0 && (
                    <p className="text-muted-foreground">{t("sip.fileAlready", { count: found.already })}</p>
                  )}
                  {reading?.source === "meroshare" && instalments.length > 0 && (
                    <p className="text-muted-foreground">{t("sip.fileWorkedOut")}</p>
                  )}
                </div>

                {found.fits === false && <Warning>{t("sip.fileWrongFund", { fund: found.name })}</Warning>}
                {unknown && <Warning>{t("sip.fileNoNav", { dates: unknown })}</Warning>}
                {unread && <Warning>{t("sip.fileUnread", { dates: unread })}</Warning>}
                {out && <Warning>{t("sip.fileUnitsOut", { dates: out })}</Warning>}

                {found.entries.length > 0 && found.fits !== false && (
                  <div className="max-h-44 overflow-y-auto border-t border-border" tabIndex={0} aria-label={found.name}>
                    <table className="w-full text-sm">
                      <thead className="sticky top-0 bg-background text-xs text-muted-foreground">
                        <tr>
                          <th scope="col" className="py-1.5 text-left font-medium">{t("sip.colDate")}</th>
                          <th scope="col" className="py-1.5 text-right font-medium">{t("sip.colNavPaid")}</th>
                          <th scope="col" className="py-1.5 text-right font-medium">{t("sip.colUnits")}</th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium">{t("sip.colAmount")}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {[...found.entries].reverse().map((e, i) => (
                          <tr key={`${e.date}-${i}`}>
                            <td className="whitespace-nowrap py-1.5">{fmtDate(e.date)}</td>
                            <td className="py-1.5 text-right font-mono">{e.kind === "instalment" ? e.nav.toFixed(2) : "-"}</td>
                            <td className="py-1.5 text-right font-mono">{fmtUnits(e.units)}</td>
                            <td className="py-1.5 pr-2 text-right font-mono">
                              {e.kind === "instalment" ? (
                                fmtMoney(amountOf(e))
                              ) : (
                                <span className="font-sans text-muted-foreground">{t("sip.noCash")}</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {fund.heldUnits !== null && settled === null && found.entries.length > 0 && found.fits !== false && (
                  <SipBalanceChoice
                    held={fund.heldUnits}
                    added={unitsAdded(found.entries.map((e) => e.units), fund)}
                    value={countUnits}
                    onChange={(value) => {
                      setChoices((c) => ({ ...c, [found.symbol]: value }));
                      setError(null);
                    }}
                  />
                )}
              </section>
            );
          })}
      </div>

      {error && (
        <p role="alert" className="flex items-start gap-1.5 text-sm text-destructive">
          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          {error}
        </p>
      )}

      {total > 0 && !stale && (
        <Button type="button" className="h-11 w-full" disabled={saving} onClick={save}>
          {saving ? t("sip.addSaving") : t(total === 1 ? "sip.fileSaveOne" : "sip.fileSave", { count: total })}
        </Button>
      )}
    </div>
  );
};
