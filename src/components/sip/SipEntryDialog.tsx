import { useId, useState, type FormEvent } from "react";
import { Plus, TriangleAlert, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SipBalanceChoice } from "@/components/sip/SipBalanceChoice";
import { SipFileImport } from "@/components/sip/SipFileImport";
import { unitsAdded } from "@/components/sip/sipFormat";
import { ToastAction } from "@/components/ui/toast";
import { useToast } from "@/hooks/use-toast";
import { currencyPrefix, fmtDate, fmtMoney } from "@/i18n/format";
import { getCalendar, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  removeSipEntries,
  saveSipEntries,
  SipBalanceChanged,
  type SipNewEntry,
  type SipRow,
  type SipSupportedFund,
} from "@/services/sipApi";

type Kind = SipNewEntry["kind"];
type Mode = Kind | "file";
const MODES: Mode[] = ["file", "instalment", "dividend_units"];
interface Draft {
  key: number;
  date: string;
  units: string;
  nav: string;
  charge: string;
  fiscalYear: string;
}

const DEFAULT_CHARGE = "5";

const toAsciiDigits = (text: string) =>
  text.replace(/[०-९]/g, (d) => String(d.charCodeAt(0) - 0x0966)).trim();

/** "1,200.5" or "१२००.५" to a number; NaN when it is not one. */
const toNumber = (text: string): number => {
  const plain = toAsciiDigits(text).replace(/[,\s]/g, "");
  return /^(\d+\.?\d*|\.\d+)$/.test(plain) ? Number(plain) : NaN;
};

const localToday = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

let nextKey = 0;
const blank = (charge: string): Draft => ({ key: nextKey++, date: "", units: "", nav: "", charge, fiscalYear: "" });
const isBlank = (d: Draft) => !d.date && !d.units.trim() && !d.nav.trim() && !d.fiscalYear.trim();

interface Props {
  /** Every fund entries can be added to */
  funds: SipSupportedFund[];
  /** Fund chosen when the form opens */
  symbol: string;
  /** Entries already saved, by fund symbol */
  savedRows: Record<string, SipRow[]>;
  onChanged: () => void;
  /** Shown on the empty page: the main button instead of the small one */
  first?: boolean;
}

/**
 * Form for adding instalments or dividend units, from a file or typed in. What was typed stays
 * when the dialog is closed by accident, and is cleared after saving.
 */
export const SipEntryDialog = ({ funds, symbol: startSymbol, savedRows, onChanged, first }: Props) => {
  const { t } = useT();
  const { toast } = useToast();
  const id = useId();
  const [symbol, setSymbol] = useState(startSymbol);
  const fund = funds.find((f) => f.symbol === symbol) ?? funds[0];
  const rows = savedRows[fund.symbol] ?? [];
  const lastCharge = [...rows].reverse().find((r) => r.kind === "instalment" && r.charge !== null)?.charge;
  const charge = lastCharge === undefined || lastCharge === null ? DEFAULT_CHARGE : String(lastCharge);

  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<Mode>(first ? "file" : "instalment");
  const kind: Kind = mode === "file" ? "instalment" : mode;
  const [drafts, setDrafts] = useState<Draft[]>(() => [blank(charge)]);
  const [choice, setChoice] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const isInstalment = kind === "instalment";
  const held = fund.heldUnits;
  // With every held unit already explained by saved entries, another entry can only be new.
  // Otherwise the balance may or may not include it, so the person has to say.
  const countUnits = choice ?? (held !== null && fund.recordedUnits >= held - 1 ? true : null);

  const addedUnits = unitsAdded(drafts.map((d) => toNumber(d.units)), fund);

  const change = (key: number, patch: Partial<Draft>) => {
    setError(null);
    setDrafts((list) => list.map((d) => (d.key === key ? { ...d, ...patch } : d)));
  };

  const warningsFor = (d: Draft): string[] => {
    const out: string[] = [];
    const nav = toNumber(d.nav);
    const units = toNumber(d.units);
    if (isInstalment && fund.nav && nav > 0 && (nav > fund.nav * 1.5 || nav < fund.nav / 1.5)) {
      out.push(t("sip.warnNav", { nav: `${currencyPrefix()} ${fund.nav.toFixed(2)}` }));
    }
    if (d.date && rows.some((r) => r.kind === kind && r.date === d.date && Math.abs(r.units - units) < 0.005)) {
      out.push(t("sip.warnDuplicate"));
    }
    return out;
  };

  /** The entries to send, or the first problem in words. */
  const read = (): SipNewEntry[] | string => {
    const entries: SipNewEntry[] = [];
    for (const [i, d] of drafts.entries()) {
      if (isBlank(d)) continue;
      const n = i + 1;
      const missing = (field: string) => t("sip.addErrRow", { n, field: t(field) });
      if (!d.date || d.date < "2000-01-01") return missing("sip.fieldDate");
      if (d.date > localToday()) return t("sip.addErrFuture", { n });
      const units = toNumber(d.units);
      if (isInstalment) {
        const nav = toNumber(d.nav);
        const fee = d.charge.trim() ? toNumber(d.charge) : 0;
        if (!(nav > 0)) return missing("sip.fieldNav");
        if (!(units > 0)) return missing("sip.fieldUnits");
        if (!(fee >= 0)) return missing("sip.fieldCharge");
        entries.push({ kind: "instalment", date: d.date, units, nav, charge: fee });
      } else {
        if (!(units > 0)) return missing("sip.fieldUnits");
        const fiscalYear = toAsciiDigits(d.fiscalYear).replace("-", "/");
        if (fiscalYear && !/^2\d{3}\/\d{2}$/.test(fiscalYear)) return t("sip.addErrFy", { n });
        entries.push({ kind: "dividend_units", date: d.date, units, fiscalYear });
      }
    }
    if (entries.length === 0) return t("sip.addErrEmpty");
    if (held !== null && countUnits === null) return t("sip.addErrBalance");
    return entries;
  };

  const undo = async (ids: string[]) => {
    try {
      await removeSipEntries(ids);
      toast({ title: t("sip.addUndone") });
      onChanged();
    } catch (e) {
      toast({ title: t("sip.removeErr", { reason: (e as Error).message }), variant: "destructive" });
    }
  };

  const finish = (ids: string[]) => {
    setOpen(false);
    onChanged();
    toast({
      title: t("sip.addDone", { count: ids.length }),
      action: (
        <ToastAction altText={t("sip.addUndo")} onClick={() => undo(ids)}>
          {t("sip.addUndo")}
        </ToastAction>
      ),
    });
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (saving) return;
    const entries = read();
    if (typeof entries === "string") {
      setError(entries);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const ids = await saveSipEntries(fund, entries, held === null ? null : countUnits);
      setDrafts([blank(charge)]);
      setChoice(null);
      finish(ids);
    } catch (e) {
      if (e instanceof SipBalanceChanged) {
        setChoice(null);
        setError(t("sip.addErrChanged"));
        onChanged();
      } else {
        setError(t("sip.addErrSave", { reason: (e as Error).message }));
      }
    } finally {
      setSaving(false);
    }
  };

  const field = (d: Draft, i: number, name: "date" | "units" | "nav" | "charge" | "fiscalYear", labelKey: string) => {
    const inputId = `${id}-${d.key}-${name}`;
    const isDate = name === "date";
    return (
      <div className="min-w-0 space-y-1">
        <label htmlFor={inputId} className="block text-xs text-muted-foreground">
          {t(labelKey)}
        </label>
        <Input
          id={inputId}
          type={isDate ? "date" : "text"}
          inputMode={isDate ? undefined : name === "fiscalYear" ? "text" : "decimal"}
          autoComplete="off"
          autoFocus={isDate && i > 0 && i === drafts.length - 1}
          min={isDate ? "2000-01-01" : undefined}
          max={isDate ? localToday() : undefined}
          placeholder={name === "fiscalYear" ? "2081/82" : undefined}
          value={d[name]}
          onChange={(e) => change(d.key, { [name]: e.target.value })}
          className={cn("h-11 sm:h-10", !isDate && "font-mono")}
        />
      </div>
    );
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !saving && setOpen(next)}>
      <DialogTrigger asChild>
        <Button
          variant={first ? "default" : "outline"}
          size={first ? "default" : "sm"}
          className={cn("shrink-0", first ? "h-11" : "h-10 sm:h-9")}
        >
          <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
          {t(first ? "sip.addFirst" : "sip.addButton")}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] max-w-xl overflow-y-auto p-4 sm:p-6">
        <DialogHeader className="pr-6 text-left">
          <DialogTitle>{t("sip.addTitle")}</DialogTitle>
          <DialogDescription>
            {t(mode === "file" ? "sip.addIntroFile" : isInstalment ? "sip.addIntro" : "sip.addIntroDividend")}
          </DialogDescription>
        </DialogHeader>

        <div className="min-w-0 space-y-4">
          <div className="space-y-1">
            <label htmlFor={`${id}-fund`} className="block text-xs text-muted-foreground">
              {t("sip.fieldFund")}
            </label>
            <select
              id={`${id}-fund`}
              value={fund.symbol}
              disabled={saving}
              onChange={(e) => {
                setSymbol(e.target.value);
                setChoice(null);
                setError(null);
              }}
              className="h-11 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:h-10"
            >
              {funds.map((f) => (
                <option key={f.symbol} value={f.symbol}>
                  {`${f.name} (${f.symbol})`}
                </option>
              ))}
            </select>
          </div>

          <div role="group" aria-label={t("sip.addKind")} className="grid grid-cols-3 gap-1 rounded-md border border-border p-1">
            {MODES.map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={mode === m}
                disabled={saving}
                onClick={() => {
                  setMode(m);
                  setError(null);
                }}
                className={cn(
                  "min-h-10 rounded px-2 text-sm font-medium leading-tight focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  mode === m ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted",
                )}
              >
                {t(m === "file" ? "sip.modeFile" : `sip.kind_${m}`)}
              </button>
            ))}
          </div>
        </div>

        {mode === "file" && (
          <SipFileImport
            funds={funds}
            symbol={fund.symbol}
            saving={saving}
            setSaving={setSaving}
            onSaved={finish}
            onChanged={onChanged}
          />
        )}

        <form onSubmit={save} className={cn("min-w-0 space-y-4", mode === "file" && "hidden")} noValidate>
          <ul className="divide-y divide-border">
            {drafts.map((d, i) => {
              const units = toNumber(d.units);
              const nav = toNumber(d.nav);
              const fee = d.charge.trim() ? toNumber(d.charge) : 0;
              const paid = isInstalment && units > 0 && nav > 0 && fee >= 0 ? units * nav + fee : null;
              const notes = [
                d.date && getCalendar() === "bs" && fmtDate(d.date),
                paid !== null && t("sip.rowPaid", { amount: fmtMoney(paid, true) }),
              ].filter(Boolean);
              return (
                <li key={d.key} className="space-y-2 py-3 first:pt-0">
                  <div className="flex items-end gap-2">
                    <div
                      className={cn(
                        "grid min-w-0 flex-1 grid-cols-2 gap-2",
                        isInstalment ? "sm:grid-cols-[1.4fr_1fr_1fr_1fr]" : "sm:grid-cols-3",
                      )}
                    >
                      {field(d, i, "date", "sip.fieldDate")}
                      {isInstalment && field(d, i, "nav", "sip.fieldNav")}
                      {field(d, i, "units", "sip.fieldUnits")}
                      {isInstalment ? field(d, i, "charge", "sip.fieldCharge") : field(d, i, "fiscalYear", "sip.fieldFy")}
                    </div>
                    {drafts.length > 1 && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-11 w-9 shrink-0 text-muted-foreground sm:h-10"
                        aria-label={t("sip.rowRemove", { n: i + 1 })}
                        onClick={() => setDrafts((list) => list.filter((x) => x.key !== d.key))}
                      >
                        <X className="h-4 w-4" aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                  {notes.length > 0 && <p className="text-sm text-muted-foreground">{notes.join(" · ")}</p>}
                  {warningsFor(d).map((w) => (
                    <p key={w} className="flex items-start gap-1.5 text-sm text-warning">
                      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      {w}
                    </p>
                  ))}
                </li>
              );
            })}
          </ul>

          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-10"
            onClick={() => setDrafts((list) => [...list, blank(list[list.length - 1]?.charge ?? charge)])}
          >
            <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
            {t("sip.addAnother")}
          </Button>

          {held !== null && addedUnits > 0 && (
            <SipBalanceChoice
              held={held}
              added={addedUnits}
              value={countUnits}
              onChange={(value) => {
                setChoice(value);
                setError(null);
              }}
            />
          )}

          {error && (
            <p role="alert" className="flex items-start gap-1.5 text-sm text-destructive">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              {error}
            </p>
          )}

          <Button type="submit" className="h-11 w-full" disabled={saving}>
            {t(saving ? "sip.addSaving" : "sip.addSave")}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
};
