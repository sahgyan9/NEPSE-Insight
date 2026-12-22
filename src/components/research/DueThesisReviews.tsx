import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useT } from "@/i18n";
import { fmtDate } from "@/i18n/format";
import { getTheses, type StockThesis } from "@/services/portfolioDb";
import { getQuarterlyData } from "@/services/quarterlyApi";
import { filingPeriodOrder, selectFilingPair } from "./thesisFilingEvidence";
import { Button } from "@/components/ui/button";

const reviewKey = "pi.reviewedThesisEvents";
const refreshInterval = 5 * 60 * 1000;
const nepalDay = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kathmandu", year: "numeric", month: "2-digit", day: "2-digit",
});

function readReviewed(): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(reviewKey) ?? "[]");
    return Array.isArray(saved) ? saved.filter((value) => typeof value === "string") : [];
  } catch {
    return [];
  }
}

interface ReviewEvent {
  key: string;
  thesis: StockThesis;
  reason: string;
}

export function DueThesisReviews() {
  const { t } = useT();
  const [reviewed, setReviewed] = useState(readReviewed);
  const theses = useQuery({
    queryKey: ["theses", "home"], queryFn: getTheses, refetchInterval: refreshInterval,
    refetchOnMount: "always", retry: 1,
  });
  const notes = Object.values(theses.data ?? {});
  const tracked = notes.filter((note) => note.measurableQuestion);
  const reports = useQueries({ queries: tracked.map(({ symbol }) => ({
    queryKey: ["thesis-quarters", symbol],
    queryFn: () => getQuarterlyData(symbol),
    refetchInterval: refreshInterval, staleTime: 30_000, retry: 1,
  })) });
  const events: ReviewEvent[] = [];
  const today = nepalDay.format(new Date());
  for (const thesis of notes) {
    if (thesis.reviewDate && thesis.reviewDate <= today) {
      events.push({
        key: JSON.stringify([thesis.symbol, "date", thesis.reviewDate]), thesis,
        reason: t("journalAlerts.due", { date: fmtDate(thesis.reviewDate) }),
      });
    }
  }
  tracked.forEach((thesis, index) => {
    const latest = selectFilingPair(reports[index].data?.quarters ?? [])?.current;
    if (!latest) return;
    const baseline = thesis.filingBaseline;
    const isNew = baseline
      ? filingPeriodOrder(latest.fy, latest.quarter) > filingPeriodOrder(baseline.fy, baseline.quarter)
      : Date.parse(latest.parsed_at) > Date.parse(thesis.savedAt);
    if (isNew) {
      events.push({
        key: JSON.stringify([thesis.symbol, "filing", latest.fy, latest.quarter, thesis.measurableQuestion]), thesis,
        reason: t("journalAlerts.filing", { period: latest.quarter_label }),
      });
    }
  });
  const pending = events.filter(({ key }) => !reviewed.includes(key));
  if (!pending.length) return null;

  function markReviewed(key: string) {
    const next = Array.from(new Set([...readReviewed(), ...reviewed, key]));
    setReviewed(next);
    try { localStorage.setItem(reviewKey, JSON.stringify(next)); } catch { /* Session-only if storage is unavailable. */ }
  }

  return (
    <div className="space-y-2 border-t border-border pt-3">
      <h3 className="text-sm font-semibold">{t("journalAlerts.title")}</h3>
      <ul className="space-y-2">
        {pending.map(({ key, thesis, reason }) => (
          <li key={key} className="rounded-lg border border-border p-3">
            <p className="text-sm font-medium">{thesis.symbol} · {reason}</p>
            {thesis.measurableQuestion && <p className="mt-1 text-sm text-muted-foreground">{thesis.measurableQuestion}</p>}
            <div className="mt-2 flex flex-wrap gap-2">
              <Button size="sm" variant="outline" asChild>
                <Link to={`/research?symbol=${encodeURIComponent(thesis.symbol)}#research-journal`}>{t("journalAlerts.open")}</Link>
              </Button>
              <Button size="sm" variant="ghost" onClick={() => markReviewed(key)}>{t("journalAlerts.reviewed")}</Button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
