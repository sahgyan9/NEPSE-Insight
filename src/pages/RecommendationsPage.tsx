import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  ArrowUpDown,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  Eye,
  History,
  Layers,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import { Header } from "@/components/Header";
import { Footer } from "@/components/Footer";
import { AIChatbot } from "@/components/AIChatbot";
import { SectionHeading } from "@/components/SectionHeading";
import { Explain } from "@/components/Explain";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { usePortfolioAnalytics } from "@/hooks/usePortfolio";
import { useApiKey } from "@/hooks/useApiKey";
import { useRiskData } from "@/services/riskApi";
import { toast } from "@/hooks/use-toast";
import { useT } from "@/i18n";
import { fmtDate, fmtMoney, fmtNumber, fmtPercent } from "@/i18n/format";
import { cn } from "@/lib/utils";

const BUDGET_PRESETS = [10000, 20000, 50000] as const;
const QUICK_EXCLUDE_CHIPS = ["NABIL", "NTC", "NMB", "SCB"] as const;

type VerdictFilter = "all" | "core" | "tactical" | "watch";
type SortKey = "rank" | "symbol" | "price" | "pe" | "roe" | "dividend" | "sizing" | "verdict";
type SortOrder = "asc" | "desc";

interface KeySafetyInfo {
  summary?: string;
  car?: number | null;
  npl?: number | null;
  cdRatio?: number | null;
  combinedRatio?: number | null;
  solvencyRatio?: number | null;
  currentRatio?: number | null;
  debtToEquity?: number | null;
  metrics?: Record<string, number | string | null | undefined>;
  breakdown?: Array<{ label: string; value: string | number | null | undefined }>;
}

interface DividendHistoryInfo {
  fiscalYear?: string | null;
  fy?: string | null;
  fy082_083?: string | number | null;
  totalPct?: number | null;
  cashPct?: number | null;
  bonusPct?: number | null;
  cashYieldPct?: number | null;
  estTotalYieldPct?: number | null;
  label?: string | null;
  status?: string | null;
  bookClosureOpen?: boolean | null;
  bookClosureDateAD?: string | null;
  bookClosureDateBS?: string | null;
  fiveYearAvgPct?: number | null;
  avg5y?: number | null;
  avg5CashPct?: number | null;
  avg5BonusPct?: number | null;
  historySummary?: string | null;
  warning?: string | null;
}

interface SizingInfo {
  shares?: number | null;
  kitta?: number | null;
  grossEquity?: number | null;
  estFeesAndDp?: number | null;
  totalCash?: number | null;
  totalCashNeeded?: number | null;
  cashBuffer?: number | null;
  oddLotWarning?: string | null;
}

interface RecommendationItem {
  rank?: number;
  sectorRank?: number;
  symbol: string;
  name?: string;
  companyName?: string;
  sector: string;
  price?: number | null;
  priceDate?: string | null;
  peTtm?: number | null;
  peReported?: number | null;
  pb?: number | null;
  roe?: number | null;
  score?: number | null;
  v4Score?: number | null;
  keySafety?: KeySafetyInfo | string | null;
  dividend?: DividendHistoryInfo | null;
  dividendHistory?: DividendHistoryInfo | null;
  deployment?: SizingInfo | null;
  sizing?: SizingInfo | null;
  shares?: number | null;
  totalCash?: number | null;
  oddLotWarning?: string | null;
  verdict?: string;
  verdictLabel?: string;
  reasons?: string[];
  riskFlags?: string[];
}

interface DeploymentOrder {
  symbol: string;
  sector?: string;
  shares?: number;
  price?: number | null;
  refPrice?: number | null;
  grossEquity?: number | null;
  estFeesAndDp?: number | null;
  totalCash?: number | null;
  totalCashNeeded?: number | null;
  oddLotWarning?: string | null;
}

interface DeploymentPlan {
  id?: string;
  name?: string;
  title?: string;
  budget?: number | null;
  orders?: DeploymentOrder[];
  grossEquity?: number | null;
  estFeesAndDp?: number | null;
  totalCash?: number | null;
  totalCashNeeded?: number | null;
  cashBuffer?: number | null;
  remainingBuffer?: number | null;
  oddLotWarning?: string | null;
  notes?: string | null;
  rationale?: string | null;
}

interface RejectedItem {
  symbol: string;
  name?: string;
  companyName?: string;
  sector?: string;
  price?: number | null;
  dividendLabel?: string | null;
  dividendStatus?: string | null;
  divYield?: number | null;
  reason?: string;
  reasons?: string[];
  flags?: string[];
}

interface PortfolioContextPayload {
  totalValue?: number | null;
  holdingCount?: number | null;
  healthGrade?: string | null;
  healthScore?: number | null;
  volatilityVsMarket?: number | null;
  volatilityPct?: number | null;
  marketVolatilityPct?: number | null;
}

interface RecommendationsApiResponse {
  asOf?: string;
  budget?: number;
  excluded?: string[];
  screenedCount?: number;
  portfolio?: PortfolioContextPayload;
  portfolioContext?: PortfolioContextPayload;
  deployments?: DeploymentPlan[] | Record<string, DeploymentPlan>;
  candidates?: RecommendationItem[];
  recommendations?: RecommendationItem[];
  rejectedSample?: RejectedItem[];
}

interface HistoryDeploymentOrder extends DeploymentOrder {
  priceNow?: number | null;
  priceNowDate?: string | null;
  priceChangePct?: number | null;
}

interface HistoryDeploymentPlan extends Omit<DeploymentPlan, "orders"> {
  orders?: HistoryDeploymentOrder[];
}

interface HistoryCandidate {
  symbol: string;
  name?: string;
  companyName?: string;
  sector: string;
  rank?: number;
  sectorRank?: number | null;
  v4Score?: number | null;
  price?: number | null;
  priceDate?: string | null;
  priceNow?: number | null;
  priceNowDate?: string | null;
  priceChangePct?: number | null;
  peTtm?: number | null;
  peReported?: number | null;
  pb?: number | null;
  roe?: number | null;
  keySafety?: KeySafetyInfo | string | null;
  keySafetySummary?: string | null;
  dividend?: DividendHistoryInfo | null;
  dividendSummary?: string | null;
  dividendStatus?: string | null;
  verdict?: string;
  verdictLabel?: string;
  deployment?: SizingInfo | null;
  sizing?: SizingInfo | null;
  shares?: number | null;
  totalCash?: number | null;
  oddLotWarning?: string | null;
  reasons?: string[];
  riskFlags?: string[];
}

interface HistorySnapshot {
  id: string;
  date: string;
  savedAt?: string | null;
  budget: number;
  excluded?: string[];
  portfolio?: PortfolioContextPayload;
  deployments?: HistoryDeploymentPlan[];
  candidates?: HistoryCandidate[];
}

interface RecommendationsHistoryResponse {
  count?: number;
  snapshots?: HistorySnapshot[];
  history?: HistorySnapshot[];
}

const SYMBOL_LINK_CLASS =
  "font-mono font-semibold text-foreground border-b border-dashed border-muted-foreground/60 hover:border-solid hover:border-primary hover:text-primary transition-colors";

const numOrNull = (v: unknown): number | null => {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") {
    const parsed = Number(v);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

const classifyVerdict = (verdict?: string): "core" | "diversifier" | "tactical" | "watch" | "avoid" => {
  const v = (verdict || "").toLowerCase();
  if (v.includes("avoid") || v.includes("reject")) return "avoid";
  if (v.includes("tactical") || v.includes("dividend")) return "tactical";
  if (v.includes("diversif")) return "diversifier";
  if (v.includes("watch") || v.includes("hold")) return "watch";
  if (v.includes("core") || v.includes("buy") || v.includes("pick")) return "core";
  return "watch";
};

const VERDICT_ORDER: Record<ReturnType<typeof classifyVerdict>, number> = {
  core: 1,
  diversifier: 2,
  tactical: 3,
  watch: 4,
  avoid: 5,
};

const VerdictBadge = ({ verdict }: { verdict?: string }) => {
  const { t } = useT();
  const kind = classifyVerdict(verdict);

  if (kind === "core") {
    return (
      <Badge variant="outline" className="gap-1 border-success/30 bg-success/10 text-success whitespace-nowrap">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{verdict || t("recommendations.verdictCore")}</span>
      </Badge>
    );
  }
  if (kind === "diversifier") {
    return (
      <Badge variant="outline" className="gap-1 border-primary/30 bg-primary/10 text-primary whitespace-nowrap">
        <Layers className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{verdict || t("recommendations.verdictDiversifier")}</span>
      </Badge>
    );
  }
  if (kind === "tactical") {
    return (
      <Badge variant="outline" className="gap-1 border-warning/30 bg-warning/10 text-warning whitespace-nowrap">
        <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{verdict || t("recommendations.verdictTactical")}</span>
      </Badge>
    );
  }
  if (kind === "avoid") {
    return (
      <Badge variant="outline" className="gap-1 border-destructive/30 bg-destructive/10 text-destructive whitespace-nowrap">
        <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{verdict || t("recommendations.verdictAvoid")}</span>
      </Badge>
    );
  }
  return (
    <Badge variant="outline" className="gap-1 border-border bg-muted text-muted-foreground whitespace-nowrap">
      <Eye className="h-3.5 w-3.5" aria-hidden="true" />
      <span>{verdict || t("recommendations.verdictWatch")}</span>
    </Badge>
  );
};

const SafetyDetails = ({ safety }: { safety?: KeySafetyInfo | string | null }) => {
  if (!safety) return <span className="text-xs text-muted-foreground">-</span>;
  if (typeof safety === "string") {
    return <span className="text-xs text-foreground">{safety}</span>;
  }

  const chips: { label: string; value: string }[] = [];
  if (safety.car !== undefined && safety.car !== null) chips.push({ label: "CAR", value: fmtPercent(safety.car, 1, false) });
  if (safety.npl !== undefined && safety.npl !== null) chips.push({ label: "NPL", value: fmtPercent(safety.npl, 2, false) });
  if (safety.cdRatio !== undefined && safety.cdRatio !== null) chips.push({ label: "CD", value: fmtPercent(safety.cdRatio, 1, false) });
  if (safety.combinedRatio !== undefined && safety.combinedRatio !== null) chips.push({ label: "CR", value: fmtPercent(safety.combinedRatio, 1, false) });
  if (safety.solvencyRatio !== undefined && safety.solvencyRatio !== null) chips.push({ label: "Solv", value: `${safety.solvencyRatio.toFixed(2)}x` });
  if (safety.currentRatio !== undefined && safety.currentRatio !== null) chips.push({ label: "Curr", value: `${safety.currentRatio.toFixed(2)}x` });
  if (safety.debtToEquity !== undefined && safety.debtToEquity !== null) chips.push({ label: "D/E", value: `${safety.debtToEquity.toFixed(2)}x` });

  if (chips.length === 0 && safety.breakdown?.length) {
    for (const item of safety.breakdown) {
      if (item.value !== null && item.value !== undefined && item.value !== "") {
        chips.push({ label: item.label, value: String(item.value) });
      }
    }
  }
  if (chips.length === 0 && safety.metrics) {
    for (const [k, v] of Object.entries(safety.metrics)) {
      if (v !== null && v !== undefined && v !== "") {
        chips.push({ label: k, value: String(v) });
      }
    }
  }

  return (
    <div className="space-y-1">
      {safety.summary ? (
        <p className="text-xs leading-relaxed text-foreground">{safety.summary}</p>
      ) : (
        chips.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {chips.map((c) => (
              <span
                key={`${c.label}-${c.value}`}
                className="inline-flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
              >
                <span>{c.label}</span>
                <span className="font-medium text-foreground">{c.value}</span>
              </span>
            ))}
          </div>
        )
      )}
    </div>
  );
};

const DividendCell = ({ div }: { div?: DividendHistoryInfo | null }) => {
  const { t } = useT();
  if (!div) return <span className="text-xs text-muted-foreground">{t("recommendations.divNone")}</span>;

  const payoutParts: string[] = [];
  if (numOrNull(div.bonusPct) && Number(div.bonusPct) > 0) payoutParts.push(`${Number(div.bonusPct).toFixed(1)}%B`);
  if (numOrNull(div.cashPct) && Number(div.cashPct) > 0) payoutParts.push(`${Number(div.cashPct).toFixed(1)}%C`);
  const payoutText =
    div.label ||
    (payoutParts.length > 0 ? payoutParts.join(" + ") : null) ||
    (typeof div.fy082_083 === "string" && div.fy082_083) ||
    (numOrNull(div.fy082_083) !== null ? fmtPercent(numOrNull(div.fy082_083), 1, false) : null) ||
    (div.totalPct !== null && div.totalPct !== undefined && div.totalPct > 0
      ? fmtPercent(div.totalPct, 1, false)
      : null);

  const statusLower = (div.status || "").toLowerCase();
  const isOpen =
    div.bookClosureOpen === true ||
    statusLower === "open" ||
    statusLower === "announced" ||
    statusLower === "book-closure-upcoming";
  const isClosed = div.bookClosureOpen === false || statusLower === "closed" || statusLower === "book-closed";
  const avg5Cash = numOrNull(div.avg5CashPct);
  const avg5Bonus = numOrNull(div.avg5BonusPct);
  const avg5 =
    numOrNull(div.fiveYearAvgPct ?? div.avg5y) ??
    (avg5Cash !== null || avg5Bonus !== null ? (avg5Cash ?? 0) + (avg5Bonus ?? 0) : null);
  const bcDate = div.bookClosureDateAD || div.bookClosureDateBS;

  return (
    <div className="space-y-1 text-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-mono font-medium text-foreground">
          {payoutText || t("recommendations.divNone")}
        </span>
        {isOpen && (
          <Badge variant="outline" className="border-primary/30 bg-primary/10 px-1.5 py-0 text-[10px] font-medium text-primary">
            {t("recommendations.divOpen")}
          </Badge>
        )}
        {!isOpen && isClosed && (
          <Badge variant="outline" className="border-border bg-muted px-1.5 py-0 text-[10px] font-medium text-muted-foreground">
            {t("recommendations.divClosed")}
          </Badge>
        )}
      </div>
      {(bcDate || avg5 !== null) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
          {bcDate && <span>{t("recommendations.divBookClose", { date: fmtDate(bcDate) })}</span>}
          {avg5 !== null && <span className="font-mono">{t("recommendations.divFiveYrAvg", { pct: fmtPercent(avg5, 1, false) })}</span>}
        </div>
      )}
      {div.historySummary && (
        <p className="text-[11px] text-muted-foreground">{div.historySummary}</p>
      )}
      {div.warning && (
        <div className="inline-flex items-center gap-1 rounded border border-warning/30 bg-warning/10 px-1.5 py-0.5 text-[11px] font-medium text-warning">
          <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>{div.warning}</span>
        </div>
      )}
    </div>
  );
};

const PePbDisplay = ({
  peTtm,
  peReported,
  pb,
  showReportedDiff = false,
}: {
  peTtm: number | null;
  peReported: number | null;
  pb: number | null;
  showReportedDiff?: boolean;
}) => {
  const { t } = useT();
  return (
    <div className="font-mono tabular-nums">
      <div className={cn((peTtm ?? peReported ?? 0) < 0 && "text-loss font-semibold")}>
        {peTtm !== null ? (
          <span>
            {peTtm.toFixed(1)}{" "}
            <span className="text-[11px] font-sans text-muted-foreground">
              {t("recommendations.peTtmLabel")}
            </span>
          </span>
        ) : peReported !== null ? (
          <span>
            {peReported.toFixed(1)}{" "}
            <span className="text-[11px] font-sans text-muted-foreground">
              {t("recommendations.peReportedLabel")}
            </span>
          </span>
        ) : (
          "-"
        )}
      </div>
      {showReportedDiff && peTtm !== null && peReported !== null && Math.abs(peTtm - peReported) >= 0.5 && (
        <div className="text-[11px] text-muted-foreground">
          {t("recommendations.peReportedLabel")}: {peReported.toFixed(1)}
        </div>
      )}
      <div className={cn("text-[11px] text-muted-foreground", pb !== null && pb < 0 && "text-loss font-semibold")}>
        {t("recommendations.pbLabel")}: {pb !== null ? pb.toFixed(2) : "-"}
      </div>
    </div>
  );
};

const PriceNowChange = ({
  priceNow,
  changePct,
}: {
  priceNow: number | null;
  changePct: number | null;
}) => {
  const { t } = useT();
  if (priceNow === null) {
    return <span className="text-xs text-muted-foreground">{t("recommendations.historyNoPriceNow")}</span>;
  }
  const isUp = changePct !== null && changePct > 0;
  const isDown = changePct !== null && changePct < 0;
  return (
    <div className="font-mono tabular-nums">
      <div className="font-medium text-foreground">{fmtMoney(priceNow, true)}</div>
      {changePct !== null && (
        <div
          className={cn(
            "inline-flex items-center justify-end gap-0.5 text-[11px] font-semibold",
            isUp && "text-profit",
            isDown && "text-loss",
            !isUp && !isDown && "text-muted-foreground"
          )}
        >
          {isUp && <TrendingUp className="h-3 w-3 shrink-0" aria-hidden="true" />}
          {isDown && <TrendingDown className="h-3 w-3 shrink-0" aria-hidden="true" />}
          <span>{changePct === 0 ? "0.00%" : fmtPercent(changePct, 2, true)}</span>
        </div>
      )}
    </div>
  );
};

const HistoryDividendCell = ({ item }: { item: HistoryCandidate }) => {
  const { t } = useT();
  if (item.dividend) {
    return <DividendCell div={item.dividend} />;
  }
  const statusLower = (item.dividendStatus || "").toLowerCase();
  const isOpen = statusLower === "open" || statusLower === "announced" || statusLower === "book-closure-upcoming";
  const isClosed = statusLower === "closed" || statusLower === "book-closed";
  return (
    <div className="space-y-1 text-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-foreground">{item.dividendSummary || t("recommendations.divNone")}</span>
        {isOpen && (
          <Badge variant="outline" className="border-primary/30 bg-primary/10 px-1.5 py-0 text-[10px] font-medium text-primary">
            {t("recommendations.divOpen")}
          </Badge>
        )}
        {!isOpen && isClosed && (
          <Badge variant="outline" className="border-border bg-muted px-1.5 py-0 text-[10px] font-medium text-muted-foreground">
            {t("recommendations.divClosed")}
          </Badge>
        )}
      </div>
    </div>
  );
};

const formatSavedTimestamp = (iso?: string | null): string => {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
};

export default function RecommendationsPage() {
  const { t } = useT();
  const { apiKey, setApiKey } = useApiKey();
  const { holdings, summary, isLoading: portfolioLoading, refetch } = usePortfolioAnalytics();
  const riskQuery = useRiskData();

  const [budget, setBudget] = useState<number>(20000);
  const [customBudgetInput, setCustomBudgetInput] = useState<string>("20000");
  const [excludedSymbols, setExcludedSymbols] = useState<string[]>([]);
  const [excludeInput, setExcludeInput] = useState<string>("");
  const [verdictFilter, setVerdictFilter] = useState<VerdictFilter>("all");
  const [sortKey, setSortKey] = useState<SortKey>("rank");
  const [sortOrder, setSortOrder] = useState<SortOrder>("asc");
  const [expandedRows, setExpandedRows] = useState<Record<string, boolean>>({});
  const [showRejected, setShowRejected] = useState<boolean>(false);

  const [activeTab, setActiveTab] = useState<"today" | "history">("today");
  const [data, setData] = useState<RecommendationsApiResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [historySnapshots, setHistorySnapshots] = useState<HistorySnapshot[]>([]);
  const [historyLoading, setHistoryLoading] = useState<boolean>(true);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [selectedSnapshotId, setSelectedSnapshotId] = useState<string | null>(null);

  const fetchHistory = useCallback(async () => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const baseUrl = import.meta.env.DEV ? "/api/nepse-server" : "http://localhost:8002";
      const res = await fetch(`${baseUrl}/api/recommendations/history`);
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const json = (await res.json()) as RecommendationsHistoryResponse | HistorySnapshot[];
      const list = Array.isArray(json) ? json : (json.snapshots ?? json.history ?? []);
      setHistorySnapshots(list);
      setSelectedSnapshotId((prev) => {
        if (prev && list.some((s) => s.id === prev)) return prev;
        return list.length > 0 ? list[0].id : null;
      });
    } catch (err) {
      console.error("Failed to fetch recommendation history", err);
      setHistoryError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const fetchRecommendations = useCallback(
    async (targetBudget: number, targetExclude: string[], showToast = false) => {
      setIsLoading(true);
      setErrorMsg(null);
      try {
        const baseUrl = import.meta.env.DEV ? "/api/nepse-server" : "http://localhost:8002";
        const excludeParam = encodeURIComponent(targetExclude.join(","));
        const url = `${baseUrl}/api/recommendations?budget=${encodeURIComponent(String(targetBudget))}&exclude=${excludeParam}`;
        const res = await fetch(url);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const json = (await res.json()) as RecommendationsApiResponse;
        setData(json);
        void fetchHistory();
        if (showToast) {
          toast({
            title: t("recommendations.refreshedTitle"),
            description: t("recommendations.refreshedBody", { budget: fmtMoney(targetBudget) }),
          });
        }
      } catch (err) {
        console.error("Failed to fetch recommendations", err);
        setErrorMsg(err instanceof Error ? err.message : "Request failed");
      } finally {
        setIsLoading(false);
      }
    },
    [fetchHistory, t]
  );

  useEffect(() => {
    void fetchHistory();
  }, [fetchHistory]);

  useEffect(() => {
    fetchRecommendations(budget, excludedSymbols);
  }, [budget, excludedSymbols, fetchRecommendations]);

  const handleRefresh = async () => {
    if (activeTab === "history") {
      await Promise.all([refetch(), fetchHistory()]);
      return;
    }
    await Promise.all([refetch(), fetchRecommendations(budget, excludedSymbols, true)]);
  };

  const applyBudgetPreset = (value: number) => {
    setBudget(value);
    setCustomBudgetInput(String(value));
  };

  const handleCustomBudgetSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = Number(customBudgetInput.replace(/,/g, "").trim());
    if (Number.isFinite(parsed) && parsed >= 500) {
      setBudget(Math.round(parsed));
    }
  };

  const toggleQuickExclude = (sym: string) => {
    setExcludedSymbols((prev) => (prev.includes(sym) ? prev.filter((s) => s !== sym) : [...prev, sym]));
  };

  const handleAddExclude = (e: React.FormEvent) => {
    e.preventDefault();
    const sym = excludeInput.trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (!sym) return;
    setExcludedSymbols((prev) => (prev.includes(sym) ? prev : [...prev, sym]));
    setExcludeInput("");
  };

  const customExcluded = excludedSymbols.filter(
    (s) => !(QUICK_EXCLUDE_CHIPS as readonly string[]).includes(s)
  );

  const rawItems = useMemo(() => data?.candidates ?? data?.recommendations ?? [], [data]);

  const verdictCounts = useMemo(() => {
    const counts = { all: rawItems.length, core: 0, tactical: 0, watch: 0 };
    for (const item of rawItems) {
      const k = classifyVerdict(item.verdictLabel ?? item.verdict);
      if (k === "core" || k === "diversifier") counts.core += 1;
      else if (k === "tactical") counts.tactical += 1;
      else if (k === "watch") counts.watch += 1;
    }
    return counts;
  }, [rawItems]);

  const filteredAndSorted = useMemo(() => {
    const filtered = rawItems.filter((item) => {
      if (verdictFilter === "all") return true;
      const k = classifyVerdict(item.verdictLabel ?? item.verdict);
      if (verdictFilter === "core") return k === "core" || k === "diversifier";
      if (verdictFilter === "tactical") return k === "tactical";
      if (verdictFilter === "watch") return k === "watch";
      return true;
    });

    const sorted = [...filtered].sort((a, b) => {
      const dir = sortOrder === "asc" ? 1 : -1;
      if (sortKey === "symbol") return dir * a.symbol.localeCompare(b.symbol);
      if (sortKey === "rank") return dir * ((a.sectorRank ?? a.rank ?? 999) - (b.sectorRank ?? b.rank ?? 999));
      if (sortKey === "price") return dir * ((numOrNull(a.price) ?? -1) - (numOrNull(b.price) ?? -1));
      if (sortKey === "pe") {
        const pa = numOrNull(a.peTtm ?? a.peReported) ?? 9999;
        const pb = numOrNull(b.peTtm ?? b.peReported) ?? 9999;
        return dir * (pa - pb);
      }
      if (sortKey === "roe") return dir * ((numOrNull(a.roe) ?? -999) - (numOrNull(b.roe) ?? -999));
      if (sortKey === "dividend") {
        const divA = a.dividend ?? a.dividendHistory;
        const divB = b.dividend ?? b.dividendHistory;
        const da = numOrNull(divA?.totalPct ?? divA?.fiveYearAvgPct ?? divA?.avg5y) ?? -1;
        const db = numOrNull(divB?.totalPct ?? divB?.fiveYearAvgPct ?? divB?.avg5y) ?? -1;
        return dir * (da - db);
      }
      if (sortKey === "sizing") {
        const sizA = a.deployment ?? a.sizing;
        const sizB = b.deployment ?? b.sizing;
        const sa = numOrNull(sizA?.shares ?? sizA?.kitta ?? a.shares) ?? -1;
        const sb = numOrNull(sizB?.shares ?? sizB?.kitta ?? b.shares) ?? -1;
        return dir * (sa - sb);
      }
      if (sortKey === "verdict") {
        return dir * (VERDICT_ORDER[classifyVerdict(a.verdictLabel ?? a.verdict)] - VERDICT_ORDER[classifyVerdict(b.verdictLabel ?? b.verdict)]);
      }
      return 0;
    });
    return sorted;
  }, [rawItems, verdictFilter, sortKey, sortOrder]);

  const deploymentPlans = useMemo<DeploymentPlan[]>(() => {
    if (!data?.deployments) return [];
    if (Array.isArray(data.deployments)) return data.deployments;
    return Object.entries(data.deployments).map(([key, plan]) => ({
      id: key,
      name: plan.name || plan.title || key,
      ...plan,
    }));
  }, [data]);

  const rejectedItems = useMemo(() => data?.rejectedSample ?? [], [data]);

  const ctx = data?.portfolio ?? data?.portfolioContext;
  const totalValue = numOrNull(ctx?.totalValue) ?? summary.currentValue;
  const healthGrade = ctx?.healthGrade ?? null;
  const healthScore = numOrNull(ctx?.healthScore);
  const volRatioFromCtx =
    numOrNull(ctx?.volatilityPct) !== null && numOrNull(ctx?.marketVolatilityPct)
      ? Number(ctx!.volatilityPct) / Number(ctx!.marketVolatilityPct)
      : null;
  const volVsMarket = numOrNull(ctx?.volatilityVsMarket) ?? volRatioFromCtx ?? riskQuery.data?.risk?.portfolio?.volatilityVsMarket ?? null;

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortOrder(key === "rank" || key === "symbol" || key === "pe" || key === "verdict" ? "asc" : "desc");
    }
  };

  const toggleRow = (sym: string) => {
    setExpandedRows((prev) => ({ ...prev, [sym]: !prev[sym] }));
  };

  const selectedSnapshot = useMemo(() => {
    if (historySnapshots.length === 0) return null;
    return historySnapshots.find((s) => s.id === selectedSnapshotId) ?? historySnapshots[0];
  }, [historySnapshots, selectedSnapshotId]);

  const SortHeader = ({ label, columnKey, alignRight = false }: { label: string; columnKey: SortKey; alignRight?: boolean }) => (
    <button
      type="button"
      onClick={() => handleSort(columnKey)}
      title={t("recommendations.sortHint", { col: label })}
      className={cn(
        "inline-flex items-center gap-1 font-semibold text-foreground hover:text-primary transition-colors",
        alignRight && "ml-auto justify-end",
        sortKey === columnKey && "text-primary"
      )}
    >
      <span>{label}</span>
      <ArrowUpDown className="h-3 w-3 shrink-0" aria-hidden="true" />
    </button>
  );

  const refreshingNow = activeTab === "history" ? historyLoading : isLoading;

  return (
    <div className="min-h-screen bg-background">
      <Header onRefresh={handleRefresh} isRefreshing={refreshingNow || portfolioLoading} />

      <main className="container space-y-6 px-4 py-6">
        <SectionHeading
          as="h1"
          title={t("recommendations.pageTitle")}
          hint={t("recommendations.pageHint")}
          route="/recommendations"
        >
          <Button
            onClick={handleRefresh}
            disabled={refreshingNow}
            variant="outline"
            size="sm"
            className="min-h-[44px] gap-2 md:min-h-0"
          >
            <RefreshCw className={cn("h-4 w-4", refreshingNow && "animate-spin")} aria-hidden="true" />
            {t("common.refresh")}
          </Button>
        </SectionHeading>

        {/* View switcher: Today's Screen | Saved History (N) */}
        <div
          className="surface inline-flex items-center gap-1 rounded-lg p-1"
          role="tablist"
          aria-label={t("recommendations.viewSwitchLabel")}
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "today"}
            onClick={() => setActiveTab("today")}
            className={cn(
              "min-h-[36px] rounded-md px-3 py-1.5 text-xs transition-colors md:min-h-0",
              activeTab === "today"
                ? "bg-primary font-semibold text-primary-foreground"
                : "font-medium text-muted-foreground hover:bg-muted/60 hover:text-foreground"
            )}
          >
            {t("recommendations.tabToday")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "history"}
            onClick={() => setActiveTab("history")}
            className={cn(
              "inline-flex min-h-[36px] items-center gap-1.5 rounded-md px-3 py-1.5 text-xs transition-colors md:min-h-0",
              activeTab === "history"
                ? "bg-primary font-semibold text-primary-foreground"
                : "font-medium text-muted-foreground hover:bg-muted/60 hover:text-foreground"
            )}
          >
            <History className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("recommendations.tabHistory", { n: historySnapshots.length })}</span>
          </button>
        </div>

        {activeTab === "today" ? (
          <>

        {/* Portfolio context strip + honest limits */}
        <section className="space-y-3" aria-label={t("recommendations.ctxPortfolioValue")}>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="surface p-4">
              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.ctxPortfolioValue")}</p>
              <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-foreground">
                {totalValue > 0 ? fmtMoney(totalValue) : "-"}
              </p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {t("recommendations.ctxHoldingsCount", { n: ctx?.holdingCount ?? holdings.length })}
              </p>
            </div>
            <div className="surface p-4">
              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.ctxHealthGrade")}</p>
              <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-foreground">
                {healthGrade ? `${healthGrade}${healthScore !== null ? ` (${healthScore.toFixed(0)}/100)` : ""}` : "-"}
              </p>
              {data?.asOf && (
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {t("recommendations.asOfDate", { date: fmtDate(data.asOf) })}
                </p>
              )}
            </div>
            <div className="surface p-4">
              <p className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
                {t("recommendations.ctxVolVsMarket")}
                <Explain
                  term="volatilityVsMarket"
                  example={
                    volVsMarket !== null
                      ? volVsMarket < 0.995
                        ? `At ${volVsMarket.toFixed(2)}x, your portfolio's yearly swings have been about ${Math.round((1 - volVsMarket) * 100)}% smaller than NEPSE's.`
                        : volVsMarket > 1.005
                          ? `At ${volVsMarket.toFixed(2)}x, your portfolio's yearly swings have been about ${Math.round((volVsMarket - 1) * 100)}% wider than NEPSE's.`
                          : `At ${volVsMarket.toFixed(2)}x, your portfolio's yearly swings have closely matched NEPSE's.`
                      : undefined
                  }
                />
              </p>
              <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-foreground">
                {volVsMarket !== null ? `${volVsMarket.toFixed(2)}x` : "-"}
              </p>
            </div>
            <div className="surface p-4">
              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.ctxUniverseCount")}</p>
              <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-foreground">
                {data?.screenedCount !== undefined ? fmtNumber(data.screenedCount) : fmtNumber(rawItems.length)}
              </p>
            </div>
          </div>

          <Alert className="border-border bg-card">
            <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
            <AlertDescription className="text-xs leading-relaxed text-muted-foreground">
              {t("recommendations.limitNotice")}
            </AlertDescription>
          </Alert>
        </section>

        {/* Controls bar */}
        <section className="surface space-y-4 p-4">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
            {/* Budget presets + custom input */}
            <div className="space-y-2">
              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.budgetLabel")}</p>
              <div className="flex flex-wrap items-center gap-2">
                {BUDGET_PRESETS.map((preset) => (
                  <Button
                    key={preset}
                    type="button"
                    size="sm"
                    variant={budget === preset ? "default" : "outline"}
                    onClick={() => applyBudgetPreset(preset)}
                    aria-pressed={budget === preset}
                    className="h-10 font-mono tabular-nums md:h-9"
                  >
                    {fmtMoney(preset)}
                  </Button>
                ))}
                <form onSubmit={handleCustomBudgetSubmit} className="flex items-center gap-1.5">
                  <Input
                    type="number"
                    min={500}
                    step={500}
                    value={customBudgetInput}
                    onChange={(e) => setCustomBudgetInput(e.target.value)}
                    placeholder={t("recommendations.customBudgetPlaceholder")}
                    aria-label={t("recommendations.customBudgetPlaceholder")}
                    className="h-10 w-36 bg-background font-mono text-sm tabular-nums md:h-9"
                  />
                  <Button type="submit" size="sm" variant="secondary" className="h-10 md:h-9">
                    {t("recommendations.applyBudget")}
                  </Button>
                </form>
              </div>
            </div>

            {/* Verdict filter */}
            <div className="space-y-2">
              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.verdictFilterLabel")}</p>
              <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("recommendations.verdictFilterLabel")}>
                {(
                  [
                    { key: "all", label: t("recommendations.filterAll", { n: verdictCounts.all }) },
                    { key: "core", label: t("recommendations.filterCore", { n: verdictCounts.core }) },
                    { key: "tactical", label: t("recommendations.filterTactical", { n: verdictCounts.tactical }) },
                    { key: "watch", label: t("recommendations.filterWatch", { n: verdictCounts.watch }) },
                  ] as { key: VerdictFilter; label: string }[]
                ).map((opt) => (
                  <Button
                    key={opt.key}
                    type="button"
                    size="sm"
                    variant={verdictFilter === opt.key ? "default" : "outline"}
                    onClick={() => setVerdictFilter(opt.key)}
                    aria-pressed={verdictFilter === opt.key}
                    className="h-10 text-xs md:h-9"
                  >
                    {opt.label}
                  </Button>
                ))}
              </div>
            </div>
          </div>

          {/* Exclusion chips & custom input */}
          <div className="border-t border-border pt-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-muted-foreground">{t("recommendations.excludeLabel")}:</span>
              {QUICK_EXCLUDE_CHIPS.map((sym) => {
                const excluded = excludedSymbols.includes(sym);
                return (
                  <button
                    key={sym}
                    type="button"
                    onClick={() => toggleQuickExclude(sym)}
                    aria-pressed={excluded}
                    className={cn(
                      "inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 font-mono text-xs font-medium transition-colors",
                      excluded
                        ? "border-destructive/40 bg-destructive/10 text-destructive"
                        : "border-border bg-background text-foreground hover:bg-muted"
                    )}
                  >
                    <span>{sym}</span>
                    {excluded && <X className="h-3 w-3" aria-hidden="true" />}
                  </button>
                );
              })}

              {customExcluded.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  onClick={() => toggleQuickExclude(sym)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-2.5 font-mono text-xs font-medium text-destructive transition-colors hover:bg-destructive/15"
                >
                  <span>{sym}</span>
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              ))}

              <form onSubmit={handleAddExclude} className="flex items-center gap-1.5">
                <Input
                  value={excludeInput}
                  onChange={(e) => setExcludeInput(e.target.value.toUpperCase())}
                  placeholder={t("recommendations.excludePlaceholder")}
                  aria-label={t("recommendations.excludePlaceholder")}
                  className="h-8 w-40 bg-background font-mono text-xs uppercase placeholder:font-sans placeholder:normal-case"
                />
                <Button type="submit" size="sm" variant="outline" className="h-8 gap-1 px-2.5 text-xs">
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t("recommendations.addExclude")}</span>
                </Button>
              </form>

              {excludedSymbols.length > 0 && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setExcludedSymbols([])}
                  className="h-8 gap-1 px-2 text-xs text-primary hover:bg-primary/10"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t("recommendations.includeAll")}</span>
                </Button>
              )}
            </div>
          </div>
        </section>

        {errorMsg && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" aria-hidden="true" />
            <AlertDescription className="text-sm">
              <span className="font-semibold">{t("recommendations.errorTitle")}:</span> {t("recommendations.errorBody")} ({errorMsg})
            </AlertDescription>
          </Alert>
        )}

        {isLoading && !data ? (
          <div className="surface flex h-44 flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-7 w-7 animate-spin text-primary" aria-hidden="true" />
            <span>{t("recommendations.loading")}</span>
          </div>
        ) : (
          <>
            {/* Deployment Plans */}
            {deploymentPlans.length > 0 && (
              <section className="space-y-3" id="deployments">
                <div>
                  <h2 className="flex items-center gap-1.5 text-lg font-semibold">
                    {t("recommendations.deploymentsTitle")}
                    <Explain term="dpCharge" />
                  </h2>
                  <p className="text-sm text-muted-foreground">{t("recommendations.deploymentsSubtitle")}</p>
                </div>

                <div className={cn("grid grid-cols-1 gap-4 md:grid-cols-2", deploymentPlans.length >= 3 && "xl:grid-cols-3")}>
                  {deploymentPlans.map((plan, idx) => {
                    const orders = plan.orders ?? [];
                    const totalCash = numOrNull(plan.totalCash ?? plan.totalCashNeeded);
                    const cashBuffer = numOrNull(plan.cashBuffer ?? plan.remainingBuffer);
                    const grossEquity = numOrNull(plan.grossEquity);
                    const estFeesAndDp = numOrNull(plan.estFeesAndDp);

                    return (
                      <div key={plan.id || plan.name || idx} className="surface space-y-3 p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
                          <div>
                            <h3 className="text-base font-semibold text-foreground">
                              {plan.title || plan.name || fmtMoney(plan.budget)}
                            </h3>
                            {(plan.rationale || plan.notes) && (
                              <p className="text-xs text-muted-foreground">{plan.rationale || plan.notes}</p>
                            )}
                          </div>
                          {plan.oddLotWarning && (
                            <Badge variant="outline" className="gap-1 border-warning/30 bg-warning/10 text-warning">
                              <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>{plan.oddLotWarning}</span>
                            </Badge>
                          )}
                        </div>

                        {orders.length === 0 ? (
                          <p className="py-2 text-xs text-muted-foreground">{t("recommendations.planNoOrders")}</p>
                        ) : (
                          <div className="divide-y divide-border">
                            {orders.map((ord) => {
                              const unitPrice = numOrNull(ord.price ?? ord.refPrice);
                              const ordCash = numOrNull(ord.totalCash ?? ord.totalCashNeeded ?? ord.grossEquity);
                              return (
                                <div key={ord.symbol} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                                  <div className="flex items-center gap-2">
                                    <Link to={`/quarterly?symbol=${ord.symbol}`} className={SYMBOL_LINK_CLASS}>
                                      {ord.symbol}
                                    </Link>
                                    {ord.sector && <span className="text-xs text-muted-foreground">{ord.sector}</span>}
                                    {ord.oddLotWarning && (
                                      <Badge variant="outline" className="border-warning/30 bg-warning/10 px-1.5 py-0 text-[10px] text-warning">
                                        {t("recommendations.oddLotShort")}
                                      </Badge>
                                    )}
                                  </div>
                                  <div className="flex items-center gap-3 font-mono text-xs tabular-nums">
                                    <span className="font-semibold text-foreground">
                                      {t("recommendations.planShares", { n: fmtNumber(ord.shares ?? 0) })}
                                    </span>
                                    {unitPrice !== null && (
                                      <span className="text-muted-foreground">
                                        {t("recommendations.planAtPrice", { price: fmtMoney(unitPrice) })}
                                      </span>
                                    )}
                                    <span className="font-semibold text-foreground">{fmtMoney(ordCash)}</span>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}

                        <dl className="grid grid-cols-2 gap-3 border-t border-border pt-3 text-xs sm:grid-cols-4">
                          <div>
                            <dt className="text-muted-foreground">{t("recommendations.planGrossEquity")}</dt>
                            <dd className="mt-0.5 font-mono font-semibold tabular-nums">{fmtMoney(grossEquity)}</dd>
                          </div>
                          <div>
                            <dt className="text-muted-foreground">{t("recommendations.planFeesDp")}</dt>
                            <dd className="mt-0.5 font-mono font-semibold tabular-nums">{fmtMoney(estFeesAndDp)}</dd>
                          </div>
                          <div>
                            <dt className="text-muted-foreground">{t("recommendations.planTotalCash")}</dt>
                            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-foreground">{fmtMoney(totalCash)}</dd>
                          </div>
                          <div>
                            <dt className="text-muted-foreground">{t("recommendations.planCashBuffer")}</dt>
                            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-profit">{fmtMoney(cashBuffer)}</dd>
                          </div>
                        </dl>
                      </div>
                    );
                  })}
                </div>
              </section>
            )}

            {/* Main Screened Recommendations */}
            <section className="space-y-3" id="candidates">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-lg font-semibold">{t("recommendations.tableTitle")}</h2>
                <span className="font-mono text-xs text-muted-foreground">
                  {t("recommendations.tableCount", { shown: filteredAndSorted.length, total: rawItems.length })}
                </span>
              </div>

              {filteredAndSorted.length === 0 ? (
                <div className="surface p-8 text-center">
                  <p className="text-sm font-medium text-foreground">{t("recommendations.emptyTitle")}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{t("recommendations.emptyBody")}</p>
                </div>
              ) : (
                <>
                  {/* Mobile sort & cards */}
                  <div className="space-y-3 md:hidden">
                    <div className="flex items-center justify-between gap-2">
                      <label htmlFor="rec-mobile-sort" className="text-xs font-medium text-muted-foreground">
                        {t("recommendations.mobileSortLabel")}
                      </label>
                      <select
                        id="rec-mobile-sort"
                        value={`${sortKey}:${sortOrder}`}
                        onChange={(e) => {
                          const [k, o] = e.target.value.split(":") as [SortKey, SortOrder];
                          setSortKey(k);
                          setSortOrder(o);
                        }}
                        className="h-10 rounded-md border border-input bg-background px-3 text-sm"
                      >
                        <option value="rank:asc">{t("recommendations.colSymbolSector")} (#)</option>
                        <option value="verdict:asc">{t("recommendations.colVerdict")}</option>
                        <option value="roe:desc">{t("recommendations.colRoe")}</option>
                        <option value="pe:asc">{t("recommendations.colPePb")}</option>
                        <option value="dividend:desc">{t("recommendations.colDividend")}</option>
                      </select>
                    </div>

                    <ul className="space-y-3">
                      {filteredAndSorted.map((item, idx) => {
                        const peTtm = numOrNull(item.peTtm);
                        const peRep = numOrNull(item.peReported);
                        const pb = numOrNull(item.pb);
                        const roe = numOrNull(item.roe);
                        const price = numOrNull(item.price);
                        const sizingObj = item.deployment ?? item.sizing;
                        const divObj = item.dividend ?? item.dividendHistory;
                        const dispName = item.name ?? item.companyName;
                        const dispRank = item.sectorRank ?? item.rank ?? idx + 1;
                        const dispVerdict = item.verdictLabel ?? item.verdict;
                        const shares = numOrNull(sizingObj?.shares ?? sizingObj?.kitta ?? item.shares);
                        const totalCash = numOrNull(sizingObj?.totalCash ?? sizingObj?.totalCashNeeded ?? item.totalCash);
                        const oddWarn = sizingObj?.oddLotWarning ?? item.oddLotWarning;
                        const expanded = !!expandedRows[item.symbol];

                        return (
                          <li key={item.symbol} className="surface space-y-3 p-4">
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                  <span className="font-mono text-xs text-muted-foreground">
                                    {t("recommendations.rankBadge", { n: dispRank })}
                                  </span>
                                  <Link
                                    to={`/quarterly?symbol=${item.symbol}`}
                                    title={dispName || item.symbol}
                                    className={cn(SYMBOL_LINK_CLASS, "text-base")}
                                  >
                                    {item.symbol}
                                  </Link>
                                </div>
                                <p className="mt-0.5 text-xs text-muted-foreground">{item.sector}</p>
                              </div>
                              <VerdictBadge verdict={dispVerdict} />
                            </div>

                            <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
                              <div>
                                <dt className="text-muted-foreground">{t("recommendations.colPrice")}</dt>
                                <dd className="font-mono text-sm font-semibold tabular-nums">{fmtMoney(price, true)}</dd>
                              </div>
                              <div>
                                <dt className="text-muted-foreground">{t("recommendations.colRoe")}</dt>
                                <dd className="font-mono text-sm font-semibold tabular-nums">
                                  {roe !== null ? fmtPercent(roe, 1, false) : "-"}
                                </dd>
                              </div>
                              <div>
                                <dt className="text-muted-foreground">{t("recommendations.colPePb")}</dt>
                                <dd>
                                  <PePbDisplay peTtm={peTtm} peReported={peRep} pb={pb} />
                                </dd>
                              </div>
                              <div>
                                <dt className="text-muted-foreground">{t("recommendations.colSizing")}</dt>
                                <dd className="font-mono tabular-nums">
                                  {shares !== null ? (
                                    <>
                                      <span className="font-semibold text-foreground">
                                        {t("recommendations.kittaUnit", { n: fmtNumber(shares) })}
                                      </span>
                                      {totalCash !== null && (
                                        <span className="block text-muted-foreground">{fmtMoney(totalCash)}</span>
                                      )}
                                    </>
                                  ) : (
                                    "-"
                                  )}
                                  {oddWarn && (
                                    <span className="mt-0.5 inline-flex items-center gap-1 text-[11px] text-warning">
                                      <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                                      {oddWarn}
                                    </span>
                                  )}
                                </dd>
                              </div>
                            </dl>

                            <div className="space-y-1.5 border-t border-border pt-2.5">
                              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.colSafety")}</p>
                              <SafetyDetails safety={item.keySafety} />
                            </div>

                            <div className="space-y-1 border-t border-border pt-2.5">
                              <p className="text-xs font-medium text-muted-foreground">{t("recommendations.colDividend")}</p>
                              <DividendCell div={divObj} />
                            </div>

                            {(item.reasons?.length || item.riskFlags?.length) ? (
                              <div className="border-t border-border pt-2">
                                <button
                                  type="button"
                                  onClick={() => toggleRow(item.symbol)}
                                  aria-expanded={expanded}
                                  className="flex min-h-[36px] w-full items-center justify-between text-xs font-medium text-primary"
                                >
                                  <span>{expanded ? t("recommendations.hideDetails") : t("recommendations.showDetails")}</span>
                                  <ChevronDown className={cn("h-4 w-4 transition-transform", expanded && "rotate-180")} aria-hidden="true" />
                                </button>
                                {expanded && (
                                  <div className="mt-2 space-y-2 text-xs">
                                    {item.reasons && item.reasons.length > 0 && (
                                      <div>
                                        <p className="font-semibold text-foreground">{t("recommendations.reasonsLabel")}</p>
                                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted-foreground">
                                          {item.reasons.map((r, i) => (
                                            <li key={i}>{r}</li>
                                          ))}
                                        </ul>
                                      </div>
                                    )}
                                    {item.riskFlags && item.riskFlags.length > 0 && (
                                      <div>
                                        <p className="font-semibold text-warning">{t("recommendations.riskFlagsLabel")}</p>
                                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-warning">
                                          {item.riskFlags.map((f, i) => (
                                            <li key={i}>{f}</li>
                                          ))}
                                        </ul>
                                      </div>
                                    )}
                                  </div>
                                )}
                              </div>
                            ) : null}
                          </li>
                        );
                      })}
                    </ul>
                  </div>

                  {/* Desktop Table */}
                  <div className="surface hidden overflow-hidden md:block">
                    <div className="overflow-x-auto">
                      <Table className="[&_th]:px-3 [&_th]:py-2.5 [&_td]:px-3 [&_td]:py-2.5">
                        <TableHeader>
                          <TableRow>
                            <TableHead className="min-w-[140px] whitespace-nowrap">
                              <SortHeader label={t("recommendations.colSymbolSector")} columnKey="symbol" />
                            </TableHead>
                            <TableHead className="text-right whitespace-nowrap">
                              <SortHeader label={t("recommendations.colPrice")} columnKey="price" alignRight />
                            </TableHead>
                            <TableHead className="text-right whitespace-nowrap">
                              <div className="flex items-center justify-end gap-1">
                                <SortHeader label={t("recommendations.colPePb")} columnKey="pe" alignRight />
                                <Explain term="pe" />
                              </div>
                            </TableHead>
                            <TableHead className="text-right whitespace-nowrap">
                              <div className="flex items-center justify-end gap-1">
                                <SortHeader label={t("recommendations.colRoe")} columnKey="roe" alignRight />
                                <Explain term="roe" />
                              </div>
                            </TableHead>
                            <TableHead className="min-w-[155px]">{t("recommendations.colSafety")}</TableHead>
                            <TableHead className="min-w-[155px]">
                              <div className="flex items-center gap-1">
                                <SortHeader label={t("recommendations.colDividend")} columnKey="dividend" />
                                <Explain term="bookClosure" />
                              </div>
                            </TableHead>
                            <TableHead className="text-right whitespace-nowrap min-w-[100px]">
                              <SortHeader label={t("recommendations.colSizing")} columnKey="sizing" alignRight />
                            </TableHead>
                            <TableHead className="min-w-[175px]">
                              <SortHeader label={t("recommendations.colVerdict")} columnKey="verdict" />
                            </TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {filteredAndSorted.map((item, idx) => {
                            const peTtm = numOrNull(item.peTtm);
                            const peRep = numOrNull(item.peReported);
                            const pb = numOrNull(item.pb);
                            const roe = numOrNull(item.roe);
                            const price = numOrNull(item.price);
                            const sizingObj = item.deployment ?? item.sizing;
                            const divObj = item.dividend ?? item.dividendHistory;
                            const dispName = item.name ?? item.companyName;
                            const dispRank = item.sectorRank ?? item.rank ?? idx + 1;
                            const dispVerdict = item.verdictLabel ?? item.verdict;
                            const shares = numOrNull(sizingObj?.shares ?? sizingObj?.kitta ?? item.shares);
                            const totalCash = numOrNull(sizingObj?.totalCash ?? sizingObj?.totalCashNeeded ?? item.totalCash);
                            const oddWarn = sizingObj?.oddLotWarning ?? item.oddLotWarning;
                            const hasDetails = !!(item.reasons?.length || item.riskFlags?.length);
                            const expanded = !!expandedRows[item.symbol];

                            return (
                              <TableRow key={item.symbol} className="align-top table-row-hover">
                                <TableCell>
                                  <div className="flex items-center gap-1.5 whitespace-nowrap">
                                    <span className="font-mono text-xs text-muted-foreground">
                                      {t("recommendations.rankBadge", { n: dispRank })}
                                    </span>
                                    <Link
                                      to={`/quarterly?symbol=${item.symbol}`}
                                      title={dispName || item.symbol}
                                      className={SYMBOL_LINK_CLASS}
                                    >
                                      {item.symbol}
                                    </Link>
                                  </div>
                                  <p className="mt-0.5 text-xs text-muted-foreground">{item.sector}</p>
                                </TableCell>

                                <TableCell className="text-right font-mono tabular-nums whitespace-nowrap">
                                  <div className="font-medium text-foreground">{fmtMoney(price, true)}</div>
                                  {item.priceDate && (
                                    <div className="text-[11px] text-muted-foreground">{fmtDate(item.priceDate)}</div>
                                  )}
                                </TableCell>

                                <TableCell className="text-right whitespace-nowrap">
                                  <PePbDisplay peTtm={peTtm} peReported={peRep} pb={pb} showReportedDiff />
                                </TableCell>

                                <TableCell className="text-right font-mono tabular-nums">
                                  <span className={cn(roe !== null && roe < 0 && "text-loss font-semibold")}>
                                    {roe !== null ? fmtPercent(roe, 1, false) : "-"}
                                  </span>
                                </TableCell>

                                <TableCell>
                                  <SafetyDetails safety={item.keySafety} />
                                </TableCell>

                                <TableCell>
                                  <DividendCell div={divObj} />
                                </TableCell>

                                <TableCell className="text-right font-mono tabular-nums">
                                  {shares !== null ? (
                                    <>
                                      <div className="font-semibold text-foreground">
                                        {t("recommendations.kittaUnit", { n: fmtNumber(shares) })}
                                      </div>
                                      {totalCash !== null && (
                                        <div className="text-[11px] text-muted-foreground">{fmtMoney(totalCash)}</div>
                                      )}
                                    </>
                                  ) : (
                                    <span className="text-xs text-muted-foreground">-</span>
                                  )}
                                  {oddWarn && (
                                    <div
                                      title={oddWarn}
                                      className="mt-1 inline-flex items-center justify-end gap-1 rounded border border-warning/30 bg-warning/10 px-1.5 py-0.5 text-[10px] font-sans font-medium text-warning whitespace-nowrap"
                                    >
                                      <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                                      <span>{t("recommendations.oddLotShort")}</span>
                                    </div>
                                  )}
                                </TableCell>

                                <TableCell>
                                  <div className="space-y-1.5">
                                    <VerdictBadge verdict={dispVerdict} />
                                    {item.reasons && item.reasons.length > 0 && (
                                      <p className="text-xs leading-snug text-muted-foreground">
                                        {expanded ? item.reasons.join(" · ") : item.reasons[0]}
                                      </p>
                                    )}
                                    {item.riskFlags && item.riskFlags.length > 0 && (
                                      <p className="flex items-start gap-1 text-xs leading-snug text-warning">
                                        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                                        <span>{expanded ? item.riskFlags.join(" · ") : item.riskFlags[0]}</span>
                                      </p>
                                    )}
                                    {hasDetails && ((item.reasons?.length ?? 0) > 1 || (item.riskFlags?.length ?? 0) > 1) && (
                                      <button
                                        type="button"
                                        onClick={() => toggleRow(item.symbol)}
                                        className="text-[11px] font-medium text-primary hover:underline"
                                      >
                                        {expanded ? t("recommendations.hideDetails") : t("recommendations.showDetails")}
                                      </button>
                                    )}
                                  </div>
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                </>
              )}
            </section>

            {/* Rejected / Traps Section */}
            {rejectedItems.length > 0 && (
              <section className="surface p-4" id="rejected">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="flex items-center gap-2 text-base font-semibold text-foreground">
                      <ShieldAlert className="h-4 w-4 text-warning" aria-hidden="true" />
                      <span>{t("recommendations.rejectedTitle", { n: rejectedItems.length })}</span>
                    </h2>
                    <p className="mt-0.5 text-xs text-muted-foreground">{t("recommendations.rejectedSubtitle")}</p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setShowRejected((v) => !v)}
                    aria-expanded={showRejected}
                    className="gap-1.5 text-xs"
                  >
                    <span>{showRejected ? t("recommendations.rejectedHide") : t("recommendations.rejectedShow")}</span>
                    <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showRejected && "rotate-180")} aria-hidden="true" />
                  </Button>
                </div>

                {showRejected && (
                  <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {rejectedItems.map((rej) => {
                      const reasons = rej.reasons?.length
                        ? rej.reasons
                        : rej.flags?.length
                          ? rej.flags
                          : rej.reason
                            ? [rej.reason]
                            : [];
                      const rejPrice = numOrNull(rej.price);
                      const rejYield = numOrNull(rej.divYield);

                      return (
                        <div key={rej.symbol} className="rounded-md border border-border bg-muted/30 p-3 text-xs space-y-1.5">
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <Link to={`/quarterly?symbol=${rej.symbol}`} className={SYMBOL_LINK_CLASS}>
                                {rej.symbol}
                              </Link>
                              {rej.sector && <span className="ml-2 text-muted-foreground">{rej.sector}</span>}
                            </div>
                            <div className="text-right font-mono tabular-nums text-muted-foreground">
                              {rejPrice !== null && <span>{fmtMoney(rejPrice)}</span>}
                              {rejYield !== null && <span className="ml-1.5">{fmtPercent(rejYield, 1, false)}</span>}
                              {rej.dividendLabel && <span className="block text-[11px]">{rej.dividendLabel}</span>}
                            </div>
                          </div>
                          {reasons.length > 0 && (
                            <ul className="space-y-0.5 text-muted-foreground">
                              {reasons.map((r, i) => (
                                <li key={i} className="flex items-start gap-1">
                                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-warning" aria-hidden="true" />
                                  <span>{r}</span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            )}
          </>
        )}
          </>
        ) : (
          <section className="space-y-4" aria-label={t("recommendations.historyTitle")}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-lg font-semibold text-foreground">{t("recommendations.historyTitle")}</h2>
                <p className="text-xs text-muted-foreground">{t("recommendations.historySubtitle")}</p>
              </div>
            </div>

            {historyError && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" aria-hidden="true" />
                <AlertDescription className="text-sm">
                  <span className="font-semibold">{t("recommendations.historyErrorTitle")}:</span> {historyError}
                </AlertDescription>
              </Alert>
            )}

            {historyLoading && historySnapshots.length === 0 ? (
              <div className="surface flex h-44 flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-7 w-7 animate-spin text-primary" aria-hidden="true" />
                <span>{t("recommendations.historyLoading")}</span>
              </div>
            ) : !historyError && historySnapshots.length === 0 ? (
              <div className="surface flex flex-col items-center justify-center gap-2 p-10 text-center">
                <History className="h-8 w-8 text-muted-foreground" aria-hidden="true" />
                <p className="text-sm font-medium text-foreground">{t("recommendations.historyEmptyTitle")}</p>
                <p className="max-w-md text-xs text-muted-foreground">{t("recommendations.historyEmptyBody")}</p>
              </div>
            ) : (
              <>
                {/* Snapshot selector pills */}
                <div
                  className="flex flex-wrap gap-2"
                  role="group"
                  aria-label={t("recommendations.historySelectLabel")}
                >
                  {historySnapshots.map((snap) => {
                    const isSelected = selectedSnapshot?.id === snap.id;
                    const topPick = snap.candidates?.[0]?.symbol;
                    const exclList = snap.excluded ?? [];
                    return (
                      <button
                        key={snap.id}
                        type="button"
                        onClick={() => setSelectedSnapshotId(snap.id)}
                        aria-pressed={isSelected}
                        className={cn(
                          "surface flex flex-col items-start gap-1 px-3 py-2 text-left text-xs transition-colors",
                          isSelected
                            ? "border-primary bg-primary/10"
                            : "hover:bg-muted/50"
                        )}
                      >
                        <div className="flex w-full items-center gap-2">
                          <span className="font-mono font-semibold text-foreground">{snap.date}</span>
                          {topPick && (
                            <Badge
                              variant="outline"
                              className="border-primary/30 bg-primary/10 px-1.5 py-0 font-mono text-[10px] font-semibold text-primary"
                            >
                              {t("recommendations.historyTopPick", { symbol: topPick })}
                            </Badge>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
                          <span className="font-mono tabular-nums text-foreground">{fmtMoney(snap.budget)}</span>
                          <span>
                            {exclList.length > 0
                              ? t("recommendations.historyExcluded", { list: exclList.join(", ") })
                              : t("recommendations.historyNoExclusions")}
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>

                {selectedSnapshot && (
                  <div className="space-y-4">
                    {/* Selected snapshot header summary */}
                    <div className="surface space-y-3 p-4">
                      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="font-mono text-base font-semibold text-foreground">
                              {selectedSnapshot.date}
                            </h3>
                            <span className="text-xs text-muted-foreground">({fmtDate(selectedSnapshot.date)})</span>
                            <Badge variant="secondary" className="font-mono text-[11px]">
                              {t("recommendations.historyCandidatesCount", {
                                n: selectedSnapshot.candidates?.length ?? 0,
                              })}
                            </Badge>
                          </div>
                          {selectedSnapshot.savedAt && (
                            <p className="mt-0.5 text-xs text-muted-foreground">
                              {t("recommendations.historySavedAt", {
                                time: formatSavedTimestamp(selectedSnapshot.savedAt),
                              })}
                            </p>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-4 text-xs">
                          <div>
                            <span className="text-muted-foreground">{t("recommendations.historyBudget")}: </span>
                            <span className="font-mono font-semibold tabular-nums text-foreground">
                              {fmtMoney(selectedSnapshot.budget)}
                            </span>
                          </div>
                          <div className="text-muted-foreground">
                            {selectedSnapshot.excluded?.length
                              ? t("recommendations.historyExcluded", { list: selectedSnapshot.excluded.join(", ") })
                              : t("recommendations.historyNoExclusions")}
                          </div>
                        </div>
                      </div>

                      {/* Recommended deployment summary */}
                      <div className="space-y-2">
                        <p className="text-xs font-medium text-muted-foreground">
                          {t("recommendations.historyDeploymentsLabel")}
                        </p>
                        {!selectedSnapshot.deployments || selectedSnapshot.deployments.length === 0 ? (
                          <p className="text-xs text-muted-foreground">{t("recommendations.historyNoDeployments")}</p>
                        ) : (
                          <div className={cn("grid grid-cols-1 gap-3 md:grid-cols-2", selectedSnapshot.deployments.length >= 3 && "xl:grid-cols-3")}>
                            {selectedSnapshot.deployments.map((plan, idx) => {
                              const orders = plan.orders ?? [];
                              const totalCash = numOrNull(plan.totalCash ?? plan.totalCashNeeded);
                              const cashBuffer = numOrNull(plan.cashBuffer ?? plan.remainingBuffer);
                              return (
                                <div
                                  key={plan.id || plan.title || idx}
                                  className="space-y-2 rounded-md border border-border bg-muted/20 p-3 text-xs"
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-semibold text-foreground">
                                      {plan.title || plan.name || fmtMoney(selectedSnapshot.budget)}
                                    </span>
                                    <div className="flex items-center gap-3 font-mono tabular-nums">
                                      {totalCash !== null && (
                                        <span className="text-foreground">{fmtMoney(totalCash)}</span>
                                      )}
                                      {cashBuffer !== null && (
                                        <span className="text-profit">{fmtMoney(cashBuffer)}</span>
                                      )}
                                    </div>
                                  </div>
                                  {orders.length > 0 && (
                                    <div className="flex flex-wrap gap-2">
                                      {orders.map((ord) => {
                                        const chg = numOrNull(ord.priceChangePct);
                                        return (
                                          <div
                                            key={ord.symbol}
                                            className="inline-flex items-center gap-1.5 rounded border border-border bg-card px-2 py-1 font-mono text-[11px]"
                                          >
                                            <Link
                                              to={`/quarterly?symbol=${ord.symbol}`}
                                              className={SYMBOL_LINK_CLASS}
                                            >
                                              {ord.symbol}
                                            </Link>
                                            <span className="text-foreground">
                                              {t("recommendations.planShares", { n: fmtNumber(ord.shares ?? 0) })}
                                            </span>
                                            {numOrNull(ord.refPrice) !== null && (
                                              <span className="text-muted-foreground">
                                                {t("recommendations.planAtPrice", { price: fmtMoney(ord.refPrice, true) })}
                                              </span>
                                            )}
                                            {chg !== null && (
                                              <span
                                                className={cn(
                                                  "font-semibold",
                                                  chg > 0 && "text-profit",
                                                  chg < 0 && "text-loss",
                                                  chg === 0 && "text-muted-foreground"
                                                )}
                                              >
                                                ({chg === 0 ? "0.00%" : fmtPercent(chg, 2, true)})
                                              </span>
                                            )}
                                          </div>
                                        );
                                      })}
                                    </div>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Snapshot candidates: Mobile cards */}
                    <div className="space-y-3 md:hidden">
                      <ul className="space-y-3">
                        {(selectedSnapshot.candidates ?? []).map((item, idx) => {
                          const peTtm = numOrNull(item.peTtm);
                          const peRep = numOrNull(item.peReported);
                          const pb = numOrNull(item.pb);
                          const roe = numOrNull(item.roe);
                          const priceThen = numOrNull(item.price);
                          const priceNow = numOrNull(item.priceNow);
                          const changePct = numOrNull(item.priceChangePct);
                          const sizingObj = item.deployment ?? item.sizing;
                          const shares = numOrNull(sizingObj?.shares ?? sizingObj?.kitta ?? item.shares);
                          const totalCash = numOrNull(sizingObj?.totalCash ?? sizingObj?.totalCashNeeded ?? item.totalCash);
                          const dispRank = item.sectorRank ?? item.rank ?? idx + 1;
                          const dispVerdict = item.verdictLabel ?? item.verdict;
                          const safetyVal = item.keySafety ?? item.keySafetySummary;

                          return (
                            <li key={`${selectedSnapshot.id}-${item.symbol}`} className="surface space-y-3 p-4">
                              <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0">
                                  <div className="flex items-center gap-2">
                                    <span className="font-mono text-xs text-muted-foreground">
                                      {t("recommendations.rankBadge", { n: dispRank })}
                                    </span>
                                    <Link
                                      to={`/quarterly?symbol=${item.symbol}`}
                                      title={item.name || item.companyName || item.symbol}
                                      className={cn(SYMBOL_LINK_CLASS, "text-base")}
                                    >
                                      {item.symbol}
                                    </Link>
                                  </div>
                                  <p className="mt-0.5 text-xs text-muted-foreground">{item.sector}</p>
                                </div>
                                <VerdictBadge verdict={dispVerdict} />
                              </div>

                              <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
                                <div>
                                  <dt className="text-muted-foreground">{t("recommendations.historyColPriceThen")}</dt>
                                  <dd className="font-mono text-sm font-semibold tabular-nums">
                                    {fmtMoney(priceThen, true)}
                                  </dd>
                                </div>
                                <div>
                                  <dt className="text-muted-foreground">{t("recommendations.historyColPriceNow")}</dt>
                                  <dd className="text-sm">
                                    <PriceNowChange priceNow={priceNow} changePct={changePct} />
                                  </dd>
                                </div>
                                <div>
                                  <dt className="text-muted-foreground">{t("recommendations.colPePb")}</dt>
                                  <dd>
                                    <PePbDisplay peTtm={peTtm} peReported={peRep} pb={pb} />
                                  </dd>
                                </div>
                                <div>
                                  <dt className="text-muted-foreground">{t("recommendations.colRoe")}</dt>
                                  <dd className="font-mono text-sm font-semibold tabular-nums">
                                    {roe !== null ? fmtPercent(roe, 1, false) : "-"}
                                  </dd>
                                </div>
                                <div>
                                  <dt className="text-muted-foreground">{t("recommendations.colSizing")}</dt>
                                  <dd className="font-mono tabular-nums">
                                    {shares !== null ? (
                                      <>
                                        <span className="font-semibold text-foreground">
                                          {t("recommendations.kittaUnit", { n: fmtNumber(shares) })}
                                        </span>
                                        {totalCash !== null && (
                                          <span className="block text-muted-foreground">{fmtMoney(totalCash)}</span>
                                        )}
                                      </>
                                    ) : (
                                      "-"
                                    )}
                                  </dd>
                                </div>
                              </dl>

                              <div className="space-y-1.5 border-t border-border pt-2.5">
                                <p className="text-xs font-medium text-muted-foreground">{t("recommendations.colSafety")}</p>
                                <SafetyDetails safety={safetyVal} />
                              </div>

                              <div className="space-y-1 border-t border-border pt-2.5">
                                <p className="text-xs font-medium text-muted-foreground">{t("recommendations.colDividend")}</p>
                                <HistoryDividendCell item={item} />
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    </div>

                    {/* Snapshot candidates: Desktop table */}
                    <div className="surface hidden overflow-hidden md:block">
                      <div className="overflow-x-auto">
                        <Table className="[&_th]:px-2.5 [&_th]:py-2.5 [&_td]:px-2.5 [&_td]:py-2.5">
                          <TableHeader>
                            <TableRow>
                              <TableHead className="min-w-[130px] whitespace-nowrap">{t("recommendations.colSymbolSector")}</TableHead>
                              <TableHead className="text-right whitespace-nowrap">{t("recommendations.historyColPriceThen")}</TableHead>
                              <TableHead className="text-right whitespace-nowrap">{t("recommendations.historyColPriceNow")}</TableHead>
                              <TableHead className="text-right whitespace-nowrap">{t("recommendations.colPePb")}</TableHead>
                              <TableHead className="text-right whitespace-nowrap">{t("recommendations.colRoe")}</TableHead>
                              <TableHead className="min-w-[140px]">{t("recommendations.colSafety")}</TableHead>
                              <TableHead className="min-w-[150px]">{t("recommendations.colDividend")}</TableHead>
                              <TableHead className="text-right whitespace-nowrap min-w-[95px]">{t("recommendations.colSizing")}</TableHead>
                              <TableHead className="min-w-[130px]">{t("recommendations.colVerdict")}</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {(selectedSnapshot.candidates ?? []).map((item, idx) => {
                              const peTtm = numOrNull(item.peTtm);
                              const peRep = numOrNull(item.peReported);
                              const pb = numOrNull(item.pb);
                              const roe = numOrNull(item.roe);
                              const priceThen = numOrNull(item.price);
                              const priceNow = numOrNull(item.priceNow);
                              const changePct = numOrNull(item.priceChangePct);
                              const sizingObj = item.deployment ?? item.sizing;
                              const shares = numOrNull(sizingObj?.shares ?? sizingObj?.kitta ?? item.shares);
                              const totalCash = numOrNull(sizingObj?.totalCash ?? sizingObj?.totalCashNeeded ?? item.totalCash);
                              const dispRank = item.sectorRank ?? item.rank ?? idx + 1;
                              const dispVerdict = item.verdictLabel ?? item.verdict;
                              const safetyVal = item.keySafety ?? item.keySafetySummary;

                              return (
                                <TableRow key={`${selectedSnapshot.id}-${item.symbol}`} className="align-top table-row-hover">
                                  <TableCell>
                                    <div className="flex items-center gap-1.5 whitespace-nowrap">
                                      <span className="font-mono text-xs text-muted-foreground">
                                        {t("recommendations.rankBadge", { n: dispRank })}
                                      </span>
                                      <Link
                                        to={`/quarterly?symbol=${item.symbol}`}
                                        title={item.name || item.companyName || item.symbol}
                                        className={SYMBOL_LINK_CLASS}
                                      >
                                        {item.symbol}
                                      </Link>
                                    </div>
                                    <p className="mt-0.5 text-xs text-muted-foreground">{item.sector}</p>
                                  </TableCell>

                                  <TableCell className="text-right font-mono tabular-nums whitespace-nowrap">
                                    <div className="font-medium text-foreground">{fmtMoney(priceThen, true)}</div>
                                    {item.priceDate && (
                                      <div className="text-[11px] text-muted-foreground">{fmtDate(item.priceDate)}</div>
                                    )}
                                  </TableCell>

                                  <TableCell className="text-right whitespace-nowrap">
                                    <PriceNowChange priceNow={priceNow} changePct={changePct} />
                                  </TableCell>

                                  <TableCell className="text-right whitespace-nowrap">
                                    <PePbDisplay peTtm={peTtm} peReported={peRep} pb={pb} showReportedDiff />
                                  </TableCell>

                                  <TableCell className="text-right font-mono tabular-nums whitespace-nowrap">
                                    <span className={cn(roe !== null && roe < 0 && "text-loss font-semibold")}>
                                      {roe !== null ? fmtPercent(roe, 1, false) : "-"}
                                    </span>
                                  </TableCell>

                                  <TableCell>
                                    <SafetyDetails safety={safetyVal} />
                                  </TableCell>

                                  <TableCell>
                                    <HistoryDividendCell item={item} />
                                  </TableCell>

                                  <TableCell className="text-right font-mono tabular-nums whitespace-nowrap">
                                    {shares !== null ? (
                                      <>
                                        <div className="font-semibold text-foreground">
                                          {t("recommendations.kittaUnit", { n: fmtNumber(shares) })}
                                        </div>
                                        {totalCash !== null && (
                                          <div className="text-[11px] text-muted-foreground">{fmtMoney(totalCash)}</div>
                                        )}
                                      </>
                                    ) : (
                                      <span className="text-xs text-muted-foreground">-</span>
                                    )}
                                  </TableCell>

                                  <TableCell>
                                    <VerdictBadge verdict={dispVerdict} />
                                  </TableCell>
                                </TableRow>
                              );
                            })}
                          </TableBody>
                        </Table>
                      </div>
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        )}

        <Footer apiKey={apiKey} onApiKeyChange={setApiKey} />
      </main>

      <AIChatbot holdings={holdings} summary={summary} />
    </div>
  );
}
