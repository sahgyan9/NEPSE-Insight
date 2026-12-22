import { useEffect, useMemo, useState } from "react";
import { Bell, Check, Clock3, ExternalLink, RotateCcw } from "lucide-react";
import { fetchPortfolioRightShares, type PortfolioRightShare } from "@/services/rightSharesApi";
import { fmtDate, fmtMoney, fmtNumber } from "@/i18n/format";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";

type ItemState = { applied?: boolean; reviewed?: boolean; snoozedUntil?: string };
type StateMap = Record<string, ItemState>;
const STORAGE_KEY = "pi_attention_rights_v1";

function readState(): StateMap {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    return Object.fromEntries(Object.entries(value).filter(([, item]) => item && typeof item === "object" && !Array.isArray(item))) as StateMap;
  } catch { return {}; }
}

function saveState(state: StateMap) {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch { /* keep this session's state */ }
}

function nepalToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kathmandu", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

function safeSource(issue: PortfolioRightShare): string | null {
  for (const raw of [issue.rightEligibilityLink, issue.announcementLink]) {
    if (!raw) continue;
    try {
      const url = new URL(raw);
      if (url.protocol === "https:" || url.protocol === "http:") return url.toString();
    } catch { /* ignore malformed source links */ }
  }
  return null;
}

function isActionable(issue: PortfolioRightShare): boolean {
  return ["announced", "book-closure-upcoming", "book-closed-pending-open", "open-now"].includes(issue.status) && !issue.allotted;
}

export function NeedsAttentionQueue() {
  const { t } = useT();
  const [issues, setIssues] = useState<PortfolioRightShare[]>([]);
  const [state, setState] = useState<StateMap>(readState);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [today, setToday] = useState(nepalToday);

  useEffect(() => {
    let alive = true;
    const refresh = () => {
      setToday(nepalToday());
      fetchPortfolioRightShares()
        .then((data) => { if (alive) { setIssues(Array.isArray(data.issues) ? data.issues : []); setFailed(false); } })
        .catch(() => { if (alive) setFailed(true); })
        .finally(() => { if (alive) setLoading(false); });
    };
    const onVisibilityChange = () => { if (document.visibilityState === "visible") refresh(); };
    refresh();
    const interval = window.setInterval(refresh, 5 * 60 * 1000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      alive = false;
      window.clearInterval(interval);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, []);

  const update = (id: string, value: ItemState) => setState((previous) => {
    const next = { ...previous, ...readState(), [id]: value };
    saveState(next);
    return next;
  });

  const actionable = useMemo(() => issues.filter((issue) => {
    if (!isActionable(issue)) return false;
    const closingDate = issue.closingDateAD?.slice(0, 10);
    if (closingDate && closingDate < today) return false;
    return true;
  }).sort((a, b) => (a.closingDateAD || "9999").localeCompare(b.closingDateAD || "9999")), [issues, today]);

  const visible = actionable.filter((issue) => {
    const item = state[issue.issueId];
    const closingDate = issue.closingDateAD?.slice(0, 10);
    return !item?.applied && (!item?.snoozedUntil || item.snoozedUntil <= today || (!!closingDate && item.snoozedUntil > closingDate));
  });
  const snoozed = actionable.filter((issue) => {
    const until = state[issue.issueId]?.snoozedUntil;
    const close = issue.closingDateAD?.slice(0, 10);
    return !state[issue.issueId]?.applied && !!until && until > today && (!close || until <= close);
  });
  const completed = issues.filter((issue) => state[issue.issueId]?.applied);

  const snooze = (issue: PortfolioRightShare, days: number) => {
    const requested = addDays(today, days);
    const close = issue.closingDateAD?.slice(0, 10);
    update(issue.issueId, { ...state[issue.issueId], snoozedUntil: close && requested > close ? close : requested });
  };

  const clearSnooze = (issue: PortfolioRightShare) => {
    const { snoozedUntil: _removed, ...rest } = state[issue.issueId] ?? {};
    update(issue.issueId, rest);
  };

  const dateLabel = (value?: string | null) => value ? fmtDate(value.slice(0, 10)) : t("attention.dateUnknown");
  const renderIssue = (issue: PortfolioRightShare, mode: "active" | "snoozed" | "completed") => {
    const source = safeSource(issue);
    const open = issue.status === "open-now";
    const close = issue.closingDateAD?.slice(0, 10);
    const canWaitOneDay = !close || close > today;
    const canWaitOneWeek = !close || close >= addDays(today, 7);
    const timing = open
      ? (issue.closingDateAD ? t("attention.openUntil", { date: dateLabel(issue.closingDateAD) }) : t("attention.openNow"))
      : <>
          {issue.bookClosureDateAD && <span>{t("attention.bookClosure", { date: dateLabel(issue.bookClosureDateAD) })}</span>}
          {issue.openingDateAD && <span>{issue.bookClosureDateAD ? " · " : ""}{t("attention.opens", { date: dateLabel(issue.openingDateAD) })}</span>}
          {issue.closingDateAD && <span>{issue.bookClosureDateAD || issue.openingDateAD ? " · " : ""}{t("attention.deadline", { date: dateLabel(issue.closingDateAD) })}</span>}
          {!issue.bookClosureDateAD && !issue.openingDateAD && !issue.closingDateAD && <span>{t("attention.dateUnknown")}</span>}
        </>;
    return <li key={issue.issueId} className="rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{issue.symbol} · {issue.companyName}</p>
          <p className="text-sm text-muted-foreground">{timing}</p>
          {state[issue.issueId]?.reviewed && mode === "active" && <p className="text-xs text-muted-foreground">{t("attention.reviewedStatus")}</p>}
        </div>
        {source && <a className="inline-flex min-h-9 items-center gap-1 text-sm text-primary hover:underline" href={source} target="_blank" rel="noopener noreferrer">{t("attention.source")} <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /></a>}
      </div>
      {(issue.entitledShares > 0 || issue.costToApply > 0) && <p className="mt-2 text-sm">
        {issue.entitledShares > 0 && t("attention.entitlement", { shares: fmtNumber(issue.entitledShares) })}
        {issue.entitledShares > 0 && issue.costToApply > 0 && " · "}
        {issue.costToApply > 0 && t("attention.cash", { amount: fmtMoney(issue.costToApply) })}
      </p>}
      <div className="mt-3 flex flex-wrap gap-2">
        {mode === "active" && <>
          {open && <Button size="sm" variant="outline" onClick={() => update(issue.issueId, { ...state[issue.issueId], applied: true, snoozedUntil: undefined })}><Check className="mr-1 h-3.5 w-3.5" />{t("attention.applied")}</Button>}
          <Button size="sm" variant="ghost" aria-pressed={!!state[issue.issueId]?.reviewed} onClick={() => update(issue.issueId, { ...state[issue.issueId], reviewed: !state[issue.issueId]?.reviewed })}>{state[issue.issueId]?.reviewed ? t("attention.reviewed") : t("attention.markReviewed")}</Button>
          {canWaitOneDay && (
            <Button size="sm" variant="ghost" onClick={() => snooze(issue, 1)}><Clock3 className="mr-1 h-3.5 w-3.5" />{t("attention.tomorrow")}</Button>
          )}
          {canWaitOneWeek && (
            <Button size="sm" variant="ghost" onClick={() => snooze(issue, 7)}><Clock3 className="mr-1 h-3.5 w-3.5" />{t("attention.week")}</Button>
          )}
        </>}
        {mode !== "active" && <>
          {mode === "snoozed" && <span className="self-center text-xs text-muted-foreground">{t("attention.remindOn", { date: dateLabel(state[issue.issueId]?.snoozedUntil) })}</span>}
          {mode === "snoozed" && <Button size="sm" variant="ghost" onClick={() => clearSnooze(issue)}><RotateCcw className="mr-1 h-3.5 w-3.5" />{t("attention.restore")}</Button>}
          {mode === "completed" && <Button size="sm" variant="ghost" onClick={() => update(issue.issueId, { ...state[issue.issueId], applied: false })}><RotateCcw className="mr-1 h-3.5 w-3.5" />{t("attention.undoApplied")}</Button>}
        </>}
      </div>
    </li>;
  };

  if (loading || (failed && issues.length === 0)) return <section className="surface p-4" aria-labelledby="needs-attention-title">
    <h2 id="needs-attention-title" className="font-semibold">{t("attention.title")}</h2>
    <p className="mt-1 text-sm text-muted-foreground">{loading ? t("attention.loading") : t("attention.unavailable")}</p>
  </section>;

  return <section className="surface space-y-3 p-4" aria-labelledby="needs-attention-title">
    <div className="flex items-start gap-2"><Bell className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" /><div>
      <h2 id="needs-attention-title" className="font-semibold">{t("attention.title")}</h2><p className="text-sm text-muted-foreground">{t("attention.subtitle")}</p>
    </div></div>
    {failed && <p className="text-sm text-warning">{t("attention.stale")}</p>}
    {visible.length === 0 ? <p className="text-sm text-muted-foreground">{t("attention.empty")}</p> : <ul className="space-y-3">{visible.map((issue) => renderIssue(issue, "active"))}</ul>}
    {snoozed.length > 0 && <details className="space-y-2"><summary className="cursor-pointer text-sm font-medium">{t("attention.snoozedCount", { count: snoozed.length })}</summary><ul className="mt-2 space-y-2">{snoozed.map((issue) => renderIssue(issue, "snoozed"))}</ul></details>}
    {completed.length > 0 && <details className="space-y-2"><summary className="cursor-pointer text-sm font-medium">{t("attention.completedCount", { count: completed.length })}</summary><ul className="mt-2 space-y-2">{completed.map((issue) => renderIssue(issue, "completed"))}</ul></details>}
  </section>;
}
