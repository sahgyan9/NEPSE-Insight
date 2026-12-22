// src/components/PortfolioImportZone.tsx
// Drag-and-drop CSV upload that imports a Meroshare portfolio (WACC Report or
// My Purchase Source export) after a read-only reconciliation preview.

import { useState, useRef, useCallback } from 'react';
import { Upload, CheckCircle2, XCircle, Loader2, FileSpreadsheet } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { importHoldingsCsv, ImportCsvResult, previewHoldingsReconciliation, HoldingsReconciliationPreview, saveHoldingsReconciliationExplanation } from '@/services/portfolioDb';
import { useT } from '@/i18n';
import { fmtDate } from '@/i18n/format';
import { cn } from '@/lib/utils';

interface PortfolioImportZoneProps {
  /** Called after a successful import so the parent can refresh portfolio data. */
  onImported?: (result: ImportCsvResult) => void;
  /** "replace" (default) treats the CSV as the full portfolio; "merge" keeps untouched holdings. */
  mode?: 'replace' | 'merge';
  /** Show the "how to get the file" steps under the box. Off when the page already shows them. */
  showHelp?: boolean;
}

type ImportState =
  | { phase: 'idle' }
  | { phase: 'dragging' }
  | { phase: 'previewing'; filename: string }
  | { phase: 'review'; filename: string; csv: string; preview: HoldingsReconciliationPreview; drafts: Record<string, string>; savingSymbol?: string; saveErrorSymbol?: string }
  | { phase: 'importing'; filename: string }
  | { phase: 'success'; result: ImportCsvResult }
  | { phase: 'error'; message: string };

export const PortfolioImportZone = ({ onImported, mode = 'replace', showHelp = true }: PortfolioImportZoneProps) => {
  const { t } = useT();
  const [state, setState] = useState<ImportState>({ phase: 'idle' });
  const fileInputRef = useRef<HTMLInputElement>(null);
  const requestIdRef = useRef(0);
  const busyRef = useRef(false);
  const lastDropRef = useRef<{ signature: string; at: number } | null>(null);

  const processFile = useCallback(async (file: File) => {
    const now = Date.now();
    const signature = `${file.name}:${file.size}:${file.lastModified}`;
    if (busyRef.current || (lastDropRef.current?.signature === signature && now - lastDropRef.current.at < 800)) return;
    lastDropRef.current = { signature, at: now };
    if (!file.name.toLowerCase().endsWith('.csv')) {
      setState({ phase: 'error', message: t('home.importNotCsv') });
      return;
    }
    busyRef.current = true;
    const requestId = ++requestIdRef.current;
    setState({ phase: 'previewing', filename: file.name });

    try {
      const text = await file.text();
      const preview = await previewHoldingsReconciliation(text, mode);
      if (requestId !== requestIdRef.current) return;
      setState({ phase: 'review', filename: file.name, csv: text, preview, drafts: {} });
    } catch (err) {
      if (requestId !== requestIdRef.current) return;
      // Server messages are English and technical; map the known ones to plain text.
      const raw = err instanceof Error ? err.message : '';
      const message = raw.includes('Failed to fetch')
        ? t('home.importNoServer')
        : /column|wacc|duplicate|invalid quantity|average cost/i.test(raw)
          ? t('home.importWrongFile')
          : t('home.importUnknown');
      setState({ phase: 'error', message });
    } finally {
      if (requestId === requestIdRef.current) busyRef.current = false;
    }
  }, [mode, t]);

  const confirmImport = async () => {
    if (state.phase !== 'review' || busyRef.current) return;
    const { csv, filename } = state;
    busyRef.current = true;
    const requestId = ++requestIdRef.current;
    setState({ phase: 'importing', filename });
    try {
      const result = await importHoldingsCsv(csv, mode, state.preview.revision);
      if (requestId !== requestIdRef.current) return;
      setState({ phase: 'success', result });
      onImported?.(result);
    } catch (err) {
      if (requestId !== requestIdRef.current) return;
      const raw = err instanceof Error ? err.message : '';
      let message = t('home.importUnknown');
      if (raw.includes('Failed to fetch')) message = t('home.importNoServer');
      if (raw === 'Portfolio changed since preview.') message = t('home.checkStale');
      setState({ phase: 'error', message });
    } finally {
      if (requestId === requestIdRef.current) busyRef.current = false;
    }
  };

  const updateExplanationDraft = (symbol: string, text: string) => setState((current) => current.phase === 'review'
    ? { ...current, drafts: { ...current.drafts, [symbol]: text } }
    : current);
  const saveExplanation = async (row: HoldingsReconciliationPreview['rows'][number]) => {
    if (state.phase !== 'review' || busyRef.current || row.difference === null || row.difference === 0) return;
    const text = (state.drafts[row.symbol] || '').trim();
    if (!text) return;
    busyRef.current = true;
    const requestId = ++requestIdRef.current;
    setState((current) => current.phase === 'review' ? { ...current, savingSymbol: row.symbol, saveErrorSymbol: undefined } : current);
    try {
      await saveHoldingsReconciliationExplanation({ symbol: row.symbol, quantity: row.quantity, evidenceFingerprint: row.evidenceFingerprint, text });
      if (requestId !== requestIdRef.current) return;
      setState((current) => current.phase === 'review' ? {
        ...current,
        savingSymbol: undefined, saveErrorSymbol: undefined,
        preview: { ...current.preview, rows: current.preview.rows.map((item) => item.symbol === row.symbol ? { ...item, explanation: text } : item) },
      } : current);
    } catch {
      if (requestId === requestIdRef.current) setState((current) => current.phase === 'review' ? { ...current, savingSymbol: undefined, saveErrorSymbol: row.symbol } : current);
    } finally {
      if (requestId === requestIdRef.current) busyRef.current = false;
    }
  };
  const reviewRows = state.phase === 'review'
    ? state.preview.rows.filter((row) => row.difference !== 0 || row.willRemove || row.willAdd || row.willUpdate)
    : [];
  const impact = state.phase === 'review' ? {
    added: state.preview.rows.filter((r) => r.willAdd).length,
    removed: mode === 'replace' ? state.preview.rows.filter((r) => r.willRemove).length : 0,
    updated: state.preview.rows.filter((r) => r.willUpdate).length,
  } : { added: 0, removed: 0, updated: 0 };

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    const file = e.dataTransfer.files?.[0];
    if (file) processFile(file);
  }, [processFile]);

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) processFile(file);
    e.target.value = '';
  };

  const reset = () => {
    requestIdRef.current++;
    busyRef.current = false;
    lastDropRef.current = null;
    setState({ phase: 'idle' });
  };

  const isIdle = state.phase === 'idle';
  const isDragging = state.phase === 'dragging';
  const isParsing = state.phase === 'previewing' || state.phase === 'importing';
  const openPicker = () => (isIdle || isDragging) && fileInputRef.current?.click();

  return (
    <div className="w-full">
      {state.phase !== 'review' && <div
        role={isIdle || isDragging ? 'button' : undefined}
        tabIndex={isIdle || isDragging ? 0 : undefined}
        aria-label={isIdle || isDragging ? t('home.importChoose') : undefined}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openPicker(); } }}
        onDragOver={(e) => { e.preventDefault(); if (isIdle || isDragging) setState({ phase: 'dragging' }); }}
        onDragLeave={() => isDragging && setState({ phase: 'idle' })}
        onDrop={handleDrop}
        onClick={openPicker}
        className={cn(
          'relative flex min-h-[180px] cursor-pointer flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed p-6 transition-colors sm:p-8',
          isDragging && 'border-primary bg-primary/10',
          isIdle && 'border-border hover:border-primary/60 hover:bg-primary/5',
          isParsing && 'cursor-wait border-primary/50 bg-primary/5',
          state.phase === 'success' && 'cursor-default border-success/50 bg-success/5',
          state.phase === 'error' && 'cursor-default border-destructive/50 bg-destructive/5',
        )}
      >
        {(isIdle || isDragging) && (
          <>
            <div className={cn('rounded-full p-4 transition-colors', isDragging ? 'bg-primary/20' : 'bg-muted')}>
              <Upload className={cn('h-8 w-8', isDragging ? 'text-primary' : 'text-muted-foreground')} aria-hidden="true" />
            </div>
            <div className="text-center">
              <p className="font-semibold text-foreground">
                {isDragging ? t('home.importDropNow') : t('home.importDrop')}
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                <span className="text-primary underline underline-offset-2">{t('home.importBrowse')}</span>
              </p>
              <p className="mt-2 max-w-sm text-xs leading-relaxed text-muted-foreground">
                {t('home.importAuto')}
              </p>
            </div>
          </>
        )}

        {isParsing && (
          <>
            <Loader2 className="h-10 w-10 animate-spin text-primary" aria-hidden="true" />
            <div className="text-center">
              <p className="font-semibold">{state.phase === 'previewing' ? t('home.checkPreviewing') : t('home.importing')}</p>
              <p className="mt-1 max-w-xs truncate text-sm text-muted-foreground">{state.filename}</p>
            </div>
          </>
        )}

        {state.phase === 'success' && (
          <>
            <CheckCircle2 className="h-10 w-10 text-success" aria-hidden="true" />
            <div className="text-center">
              <p className="font-semibold text-success">
                {t('home.importDone', { count: state.result.imported })}
              </p>
              {state.result.skipped > 0 && (
                <p className="mt-1 text-xs text-muted-foreground">
                  {t('home.importSkipped', { count: state.result.skipped })}
                </p>
              )}
              {state.result.diff?.hadPrevious && (
                <div className="mt-2 rounded-md border border-border bg-card px-3 py-2 text-left text-xs text-muted-foreground">
                  <p className="font-semibold text-foreground">{t('home.importDiffTitle')}</p>
                  <ul className="mt-1 space-y-0.5">
                    {state.result.diff.added.length > 0 && (
                      <li className="text-success">
                        {t('home.importDiffAdded', {
                          count: state.result.diff.added.length,
                          symbols: state.result.diff.added.map((a) => a.symbol).join(', '),
                        })}
                      </li>
                    )}
                    {state.result.diff.removed.length > 0 && (
                      <li className="text-destructive">
                        {t('home.importDiffRemoved', {
                          count: state.result.diff.removed.length,
                          symbols: state.result.diff.removed.map((r) => r.symbol).join(', '),
                        })}
                      </li>
                    )}
                    {state.result.diff.updated.length > 0 && (
                      <li>
                        {t('home.importDiffUpdated', {
                          count: state.result.diff.updated.length,
                          symbols: state.result.diff.updated.map((u) => u.symbol).join(', '),
                        })}
                      </li>
                    )}
                    {state.result.diff.unchangedCount > 0 && (
                      <li>{t('home.importDiffUnchanged', { count: state.result.diff.unchangedCount })}</li>
                    )}
                  </ul>
                </div>
              )}
              <p className="mt-1 text-xs text-muted-foreground">{t('home.importReady')}</p>
            </div>
            <Button variant="outline" onClick={reset} className="mt-2 h-11 sm:h-9">
              {t('home.importAnother')}
            </Button>
          </>
        )}

        {state.phase === 'error' && (
          <>
            <XCircle className="h-10 w-10 text-destructive" aria-hidden="true" />
            <div className="text-center">
              <p className="font-semibold text-destructive">{t('home.importFailed')}</p>
              <p className="mt-1 max-w-xs text-sm leading-relaxed text-muted-foreground">{state.message}</p>
            </div>
            <Button variant="outline" onClick={reset} className="mt-2 h-11 sm:h-9">
              {t('home.importTryAgain')}
            </Button>
          </>
        )}

        <input
          ref={fileInputRef}
          type="file"
          accept=".csv,text/csv"
          className="hidden"
          onChange={handleFileSelect}
        />
      </div>}

      {state.phase === 'review' && (
        <section className="mt-3 rounded-xl border border-border bg-card p-4" aria-labelledby="holdings-check-title">
          <h3 id="holdings-check-title" className="font-semibold text-foreground">{t('home.checkHoldingsTitle')}</h3>
          <p className="mt-1 break-all text-sm text-muted-foreground">{state.filename}</p>
          <p className="mt-1 text-sm text-muted-foreground">{t('home.checkHoldingsEvidence')}</p>
          <p className="mt-1 text-sm text-muted-foreground">{t('home.checkImportImpact', { added: impact.added, removed: impact.removed, updated: impact.updated, skipped: state.preview.skipped })}</p>
          {reviewRows.length > 0 && (
            <div className="mt-3 max-h-56 overflow-auto rounded-lg border border-border">
              <table className="w-full text-left text-xs"><thead className="bg-muted/60"><tr>
                <th className="p-2">{t('home.checkSymbol')}</th><th className="p-2">{t('home.checkCurrent')}</th><th className="p-2">{t('home.checkCsv')}</th><th className="p-2">{t('home.checkTarget')}</th><th className="p-2">{t('home.checkRecorded')}</th><th className="p-2">{t('home.checkDifference')}</th><th className="p-2">{t('home.checkEvidence')}</th>
              </tr></thead><tbody>{reviewRows.map((row) => <tr key={row.symbol} className="border-t border-border">
                <td className="p-2 font-medium">{row.symbol}{row.willRemove && <span className="ml-1 text-destructive">{t('home.checkRemoved')}</span>}{row.willAdd && <span className="ml-1 text-success">{t('home.checkAdded')}</span>}{row.willUpdate && <span className="ml-1 text-primary">{t('home.checkUpdated')}</span>}</td>
                <td className="p-2">{row.currentQuantity} @ {row.currentAvgCost}</td>
                <td className="p-2">{row.csvQuantity ?? '—'}{row.csvQuantity !== null ? ` @ ${row.avgCost}` : ''}</td>
                <td className="p-2">{row.willRemove ? '—' : `${row.quantity} @ ${row.avgCost}`}</td><td className="p-2">{row.recorded}</td>
                <td className="p-2">{row.difference === null ? '—' : `${row.difference > 0 ? '+' : ''}${row.difference}`}</td>
                <td className="p-2">{row.evidence.map((e) => `${e.type} ${e.quantity} (${e.count}) — ${e.sources.join('/')}`).join(', ') || t('home.checkNoEvidence')}</td>
              </tr>)}</tbody></table>
            </div>
          )}
          <div className="max-h-64 overflow-y-auto">
          {reviewRows.filter((row) => row.difference !== null && row.difference !== 0).map((row) => <div key={`note-${row.symbol}`} className="mt-3 rounded-lg border border-border p-3">
            <label className="block text-sm font-medium" htmlFor={`recon-note-${row.symbol}`}>{t('home.checkExplain', { symbol: row.symbol })}</label>
            {row.bonusHint && (
              <p className="mt-1 text-sm text-muted-foreground">
                {t('home.checkBonusHint', { ...row.bonusHint, closed: fmtDate(row.bonusHint.bookClosure), listed: fmtDate(row.bonusHint.listingDate) })}
              </p>
            )}
            {row.explanation && <p className="mt-1 text-sm text-muted-foreground">{t('home.checkSavedExplanation', { text: row.explanation })}</p>}
            {state.saveErrorSymbol === row.symbol && <p className="mt-1 text-sm text-destructive">{t('home.checkSaveError')}</p>}
            <div className="mt-2 flex flex-col gap-2 sm:flex-row">
              <input id={`recon-note-${row.symbol}`} maxLength={1000} value={state.drafts[row.symbol] ?? row.explanation} onChange={(e) => updateExplanationDraft(row.symbol, e.target.value)} className="min-h-10 min-w-0 flex-1 rounded-md border border-input bg-background px-3 text-sm" placeholder={t('home.checkExplainPlaceholder')} />
              <Button variant="outline" onClick={() => saveExplanation(row)} disabled={!!state.savingSymbol || !(state.drafts[row.symbol] || '').trim()} className="min-h-10">{state.savingSymbol === row.symbol ? t('home.checkSaving') : t('home.checkSaveExplanation')}</Button>
            </div>
          </div>)}
          </div>
          {reviewRows.length === 0 && <p className="mt-2 text-sm text-success">{t('home.checkNoDifferences')}</p>}
          {state.preview.skipped > 0 && <p className="mt-2 text-xs text-muted-foreground">{t('home.checkSkipped', { count: state.preview.skipped, symbols: state.preview.skippedSymbols.join(', ') })}</p>}
          <p className="mt-3 text-xs text-muted-foreground">{t('home.checkLimitations')}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button onClick={confirmImport} disabled={!!state.savingSymbol} className="min-h-10">{t('home.checkConfirm')}</Button>
            <Button variant="outline" onClick={reset} disabled={!!state.savingSymbol} className="min-h-10">{t('home.checkCancel')}</Button>
          </div>
        </section>
      )}

      {showHelp && (
        <div className="mt-4 rounded-lg border border-border bg-muted/30 p-4">
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-foreground">
            <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
            {t('home.importHelpTitle')}
          </div>
          <ol className="list-inside list-decimal space-y-1.5 text-sm leading-relaxed text-muted-foreground">
            <li>{t('home.emptyStep1')}</li>
            <li>{t('home.emptyStep2')}</li>
            <li>{t('home.emptyStep3')}</li>
          </ol>
        </div>
      )}
    </div>
  );
};
