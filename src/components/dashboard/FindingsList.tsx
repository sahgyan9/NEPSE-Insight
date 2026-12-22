import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { CircleAlert, Clock, Info, OctagonAlert, TriangleAlert, ArrowRight, type LucideIcon } from "lucide-react";
import type { FindingSeverity, RiskFinding } from "@/services/riskApi";
import { useT } from "@/i18n";
import { findingText } from "@/lib/findingText";
import { cn } from "@/lib/utils";

const SNOOZE_KEY = "pi_snoozed_findings_v1";
const SNOOZE_MS = 30 * 24 * 60 * 60 * 1000;

const readSnoozed = (): Record<string, number> => {
  try {
    const raw = localStorage.getItem(SNOOZE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, number>;
    const now = Date.now();
    const active: Record<string, number> = {};
    for (const [k, exp] of Object.entries(parsed)) {
      if (typeof exp === "number" && exp > now) active[k] = exp;
    }
    return active;
  } catch {
    return {};
  }
};

const writeSnoozed = (map: Record<string, number>) => {
  try {
    localStorage.setItem(SNOOZE_KEY, JSON.stringify(map));
  } catch {
    // ignore storage errors
  }
};

const findingKey = (f: RiskFinding): string => {
  const target = typeof f.params?.symbol === "string"
    ? f.params.symbol
    : typeof f.params?.sector === "string"
      ? f.params.sector
      : "all";
  return `${f.code}:${target}`;
};

const STYLE: Record<FindingSeverity, { rule: string; icon: LucideIcon; tone: string; label: string }> = {
  high: { rule: "border-l-destructive", icon: OctagonAlert, tone: "text-destructive", label: "findings.sevHigh" },
  medium: { rule: "border-l-warning", icon: TriangleAlert, tone: "text-warning", label: "findings.sevMedium" },
  low: { rule: "border-l-primary", icon: CircleAlert, tone: "text-primary", label: "findings.sevLow" },
  info: { rule: "border-l-border", icon: Info, tone: "text-muted-foreground", label: "findings.sevInfo" },
};

/** Where each finding's detail lives on the risk page. */
const DETAIL_ANCHOR: Record<string, string> = {
  concentration: "#holdings-risk",
  fund_concentration: "#holdings-risk",
  risk_heavy: "#money-vs-risk",
  sector_risk: "#money-vs-risk",
  correlated_pair: "#correlation",
  above_market_risk: "#growth",
  few_effective_holdings: "#correlation",
  coverage: "#coverage",
  vs_benchmark: "#growth",
};

interface FindingsListProps {
  findings: RiskFinding[];
  limit?: number;
  layout?: "stack" | "grid";
}

/** Prioritised list: severity is shown by the left rule, the icon and a text label. */
export const FindingsList = ({ findings, limit = 5, layout = "stack" }: FindingsListProps) => {
  const { t } = useT();
  const [snoozed, setSnoozed] = useState<Record<string, number>>(() => readSnoozed());
  const [showSnoozed, setShowSnoozed] = useState(false);

  const { active, snoozedCount } = useMemo(() => {
    const act: RiskFinding[] = [];
    let count = 0;
    for (const f of findings) {
      if (snoozed[findingKey(f)]) {
        count++;
        if (showSnoozed) act.push(f);
      } else {
        act.push(f);
      }
    }
    return { active: act, snoozedCount: count };
  }, [findings, snoozed, showSnoozed]);

  const toggleSnooze = (key: string) => {
    setSnoozed((prev) => {
      const next = { ...prev };
      if (next[key]) delete next[key];
      else next[key] = Date.now() + SNOOZE_MS;
      writeSnoozed(next);
      return next;
    });
  };

  const shown = active.slice(0, limit);
  if (shown.length === 0 && snoozedCount === 0) {
    return <p className="py-6 text-center text-sm leading-relaxed text-muted-foreground">{t("findings.empty")}</p>;
  }
  const listClass =
    layout === "grid" && shown.length > 1
      ? "grid grid-cols-1 gap-2.5 md:grid-cols-2"
      : "space-y-2";
  return (
    <div className="space-y-2">
      {shown.length === 0 ? (
        <p className="py-4 text-center text-sm leading-relaxed text-muted-foreground">{t("findings.allSnoozed")}</p>
      ) : (
        <ul className={listClass}>
          {shown.map((f, i) => {
            const st = STYLE[f.severity] ?? STYLE.info;
            const Icon = st.icon;
            const label = t(st.label);
            const text = findingText(f);
            const key = findingKey(f);
            const isSnoozed = Boolean(snoozed[key]);
            const sym = typeof f.params?.symbol === "string" ? f.params.symbol : null;
            return (
              <li
                key={`${key}-${i}`}
                className={cn(
                  "rounded-md border border-l-4 border-border bg-card p-3",
                  st.rule,
                  isSnoozed && "opacity-65",
                )}
              >
                <div className="flex items-start gap-2.5">
                  <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", st.tone)} aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className={cn("text-[11px] font-semibold uppercase tracking-wide", st.tone)}>
                        {label}
                        <span className="sr-only">: </span>
                      </span>
                      <button
                        type="button"
                        onClick={() => toggleSnooze(key)}
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                        title={isSnoozed ? t("findings.unsnooze") : t("findings.snooze30")}
                      >
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        {isSnoozed ? t("findings.unsnooze") : t("findings.snooze30")}
                      </button>
                    </div>
                    <p className="text-sm font-semibold leading-relaxed">{text.title}</p>
                    {text.detail && <p className="mt-0.5 text-sm leading-relaxed text-muted-foreground">{text.detail}</p>}
                    <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
                      <Link
                        to={`/risk${DETAIL_ANCHOR[f.code] ?? ""}`}
                        className="inline-flex min-h-[44px] items-center gap-1 text-sm font-medium text-primary hover:underline sm:min-h-0 sm:text-xs"
                      >
                        {t("findings.seeDetail")} <ArrowRight className="h-3 w-3" aria-hidden="true" />
                      </Link>
                      {sym && (
                        <Link
                          to={`/quarterly?symbol=${encodeURIComponent(sym)}`}
                          className="inline-flex min-h-[44px] items-center gap-1 text-sm font-medium text-muted-foreground hover:text-primary hover:underline sm:min-h-0 sm:text-xs"
                        >
                          {t("findings.inspectSymbol", { symbol: sym })} <ArrowRight className="h-3 w-3" aria-hidden="true" />
                        </Link>
                      )}
                    </div>
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {snoozedCount > 0 && (
        <button
          type="button"
          onClick={() => setShowSnoozed((v) => !v)}
          className="text-xs text-muted-foreground hover:text-foreground hover:underline"
        >
          {showSnoozed
            ? t("findings.hideSnoozed")
            : t("findings.showSnoozed", { count: snoozedCount })}
        </button>
      )}
    </div>
  );
};
