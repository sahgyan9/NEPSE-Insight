import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Loader2, TriangleAlert, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Header } from "@/components/Header";
import { Footer } from "@/components/Footer";
import { PortfolioSummaryCards } from "@/components/PortfolioSummaryCards";
import { HoldingsTable } from "@/components/HoldingsTable";
import { PerformanceChart } from "@/components/PerformanceChart";
import { PortfolioValueTrendChart } from "@/components/PortfolioValueTrendChart";
import { AIRecommendations } from "@/components/AIRecommendations";
import { TopPerformers } from "@/components/TopPerformers";
import { DividendSummaryCard } from "@/components/DividendTracker";
import { MarketContextDisplay } from "@/components/MarketContext";
import { AIChatbot } from "@/components/AIChatbot";
import { WatchlistTable } from "@/components/WatchlistTable";
import { PortfolioNewsFeed } from "@/components/PortfolioNewsFeed";
import { PortfolioHealthScore } from "@/components/PortfolioHealthScore";
import { SectorAllocationChart } from "@/components/SectorAllocationChart";
import { TopHoldingsBars } from "@/components/dashboard/TopHoldingsBars";
import { ReturnAttributionCard } from "@/components/dashboard/ReturnAttributionCard";
import { ReturnVsMarket } from "@/components/dashboard/ReturnVsMarket";
import { FindingsList } from "@/components/dashboard/FindingsList";
import { SimpleHome } from "@/components/simple/SimpleHome";
import { SinceLastVisitCard } from "@/components/simple/SinceLastVisitCard";
import { DatabaseDownState, NoPortfolioState } from "@/components/simple/HomeStates";
import { SAMPLE_PREVIEW_HOLDINGS, SAMPLE_PREVIEW_RISK, SAMPLE_PREVIEW_SUMMARY } from "@/data/samplePreview";
import { Skeleton } from "@/components/ui/skeleton";
import { usePortfolioAnalytics } from "@/hooks/usePortfolio";
import { useApiKey } from "@/hooks/useApiKey";
import { useViewMode } from "@/hooks/useViewMode";
import { useRiskData } from "@/services/riskApi";
import { SectionHeading } from "@/components/SectionHeading";
import { RealizedStrip } from "@/components/realized/RealizedStrip";
import { SoldSharesTable } from "@/components/realized/SoldSharesTable";
import { SoldTodayLine } from "@/components/realized/SoldTodayLine";
import { JumpLinks } from "@/components/JumpLinks";
import { toast } from "@/hooks/use-toast";
import { useT } from "@/i18n";
import { NeedsAttentionQueue } from "@/components/NeedsAttentionQueue";
import { DueThesisReviews } from "@/components/research/DueThesisReviews";

const timeOf = (d: Date) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

const Section = ({ id, question, hint, children }: { id: string; question: string; hint?: string; children: ReactNode }) => (
  <section id={id} className="space-y-3">
    <SectionHeading title={question} hint={hint} route="/" section={id} />
    {children}
  </section>
);

const Index = () => {
  const { t } = useT();
  const { isSimple } = useViewMode();
  const { apiKey, setApiKey: handleApiKeyChange } = useApiKey();
  const [samplePreview, setSamplePreview] = useState(false);

  const { holdings, summary, sectorData, attribution, topPerformers, worstPerformers, isLoading, error, lastUpdated, refetch, dbConnection, isEmpty, dividendFiscalYear, setDividendFiscalYear } =
    usePortfolioAnalytics();

  const risk = useRiskData();
  const isPreview = isEmpty && samplePreview;
  const activeHoldings = isPreview ? SAMPLE_PREVIEW_HOLDINGS : holdings;
  const activeSummary = isPreview ? SAMPLE_PREVIEW_SUMMARY : summary;
  const activeSectorData = useMemo(() => {
    if (!isPreview) return sectorData;
    const map: Record<string, number> = {};
    for (const h of SAMPLE_PREVIEW_HOLDINGS) map[h.sector] = (map[h.sector] || 0) + h.currentValue;
    return Object.entries(map).map(([name, value]) => ({ name, value }));
  }, [isPreview, sectorData]);
  const activeTopPerformers = useMemo(
    () => (isPreview ? [...SAMPLE_PREVIEW_HOLDINGS].sort((a, b) => b.gainLossPercent - a.gainLossPercent) : topPerformers),
    [isPreview, topPerformers],
  );
  const activeWorstPerformers = useMemo(
    () => (isPreview ? [...SAMPLE_PREVIEW_HOLDINGS].sort((a, b) => a.gainLossPercent - b.gainLossPercent) : worstPerformers),
    [isPreview, worstPerformers],
  );
  const riskData = isPreview ? SAMPLE_PREVIEW_RISK : risk.data?.risk;
  const initialLoad = !isPreview && isLoading && holdings.length === 0;
  // Database could not be reached and there is nothing real to show yet
  const dbDown = dbConnection === "unreachable" && holdings.length === 0;

  const freshness = useMemo(() => {
    let live = 0;
    let cached = 0;
    const stale: string[] = [];
    for (const h of activeHoldings) {
      if (h.priceSource === "live") live++;
      else if (h.priceSource === "cached") cached++;
      else stale.push(h.scrip);
    }
    return { live, cached, stale, total: activeHoldings.length };
  }, [activeHoldings]);

  const handleRefresh = async () => {
    await refetch();
    risk.refetch();
    toast({
      title: t("home.refreshedTitle"),
      description: lastUpdated ? t("home.refreshedAt", { time: timeOf(lastUpdated) }) : t("home.refreshedBody"),
    });
  };

  const handlePortfolioImported = async () => {
    await refetch();
    risk.refetch();
    toast({ title: t("home.importedTitle"), description: t("home.importedBody") });
  };

  useEffect(() => {
    // The hook's message is technical English; show a plain translated notice instead.
    if (error) {
      toast({ title: t("home.priceNoticeTitle"), description: t("home.priceNoticeBody"), variant: "default" });
    }
  }, [error, t]);

  const connectionLine = (
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs leading-relaxed text-muted-foreground">
      {dbConnection === "connecting" ? (
        <span className="flex items-center gap-1.5">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          {t("home.statusConnecting")}
        </span>
      ) : dbConnection === "unreachable" ? (
        <span className="flex items-center gap-1.5 text-warning">
          <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t("home.statusUnreachable")}
        </span>
      ) : isLoading && !isPreview && !lastUpdated ? (
        <span className="flex items-center gap-1.5">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          {t(holdings.length > 0 ? "home.statusSavedPrices" : "home.statusGettingPrices")}
        </span>
      ) : !isPreview && freshness.stale.length > 0 ? (
        <span className="flex items-start gap-1.5 text-warning">
          <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {freshness.stale.length <= 3
            ? t("home.statusOldPrices", { symbols: freshness.stale.join(", ") })
            : t("home.statusOldPricesMany", { count: freshness.stale.length })}
        </span>
      ) : (
        <span>{t("home.statusOk")}</span>
      )}
      {lastUpdated && (
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          {!isPreview && freshness.total > 0 && (
            <span className={freshness.live < freshness.total ? "text-warning" : undefined}>
              {freshness.live < freshness.total
                ? t("home.freshnessMixed", { live: freshness.live, total: freshness.total, cached: freshness.total - freshness.live })
                : t("home.freshnessAllLive", { count: freshness.live })}
            </span>
          )}
          <span className="flex items-center gap-1">
            {isLoading && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
            {t("common.updated", { time: timeOf(lastUpdated) })}
          </span>
        </span>
      )}
    </div>
  );

  const previewBanner = isPreview && (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3.5 py-2.5 text-sm">
      <span className="text-foreground">{t("home.sampleBanner")}</span>
      <Button
        variant="ghost"
        size="sm"
        className="h-8 gap-1 px-2 text-xs"
        onClick={() => setSamplePreview(false)}
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
        {t("home.sampleExit")}
      </Button>
    </div>
  );

  return (
    <div className="min-h-screen bg-background">
      <Header onRefresh={handleRefresh} isRefreshing={isLoading} />

      {dbDown ? (
        <main className="container px-4 py-10 sm:py-16">
          <DatabaseDownState onRetry={() => refetch()} retrying={isLoading} />
        </main>
      ) : isEmpty && !isPreview ? (
        <main className="container px-4 py-10 sm:py-16">
          <NoPortfolioState onImported={handlePortfolioImported} onPreviewSample={() => setSamplePreview(true)} />
        </main>
      ) : isSimple ? (
        <main className="container space-y-6 px-4 py-6">
          <div className="mx-auto w-full max-w-[640px] space-y-3">
            {previewBanner}
            {connectionLine}
          </div>
          <SimpleHome
            holdings={activeHoldings}
            summary={activeSummary}
            loading={initialLoad}
            pricesLoading={!isPreview && isLoading}
            risk={{ data: riskData, isLoading: !isPreview && risk.isLoading, isError: !isPreview && risk.isError }}
            isPreview={isPreview}
          />
          <Footer apiKey={apiKey} onApiKeyChange={handleApiKeyChange} />
        </main>
      ) : (
        <main className="container space-y-8 px-4 py-6">
          {previewBanner}
          {connectionLine}

          {(!isLoading || isPreview) && (
            <SinceLastVisitCard
              holdings={activeHoldings}
              summary={activeSummary}
              loading={!isPreview && isLoading}
              isPreview={isPreview}
              noticesAnchor="#news"
            />
          )}

          <JumpLinks />

          <div className="space-y-2">
            <MarketContextDisplay
              compact
              portfolioToday={{ amount: activeSummary.todayChange, percent: activeSummary.todayChangePercent }}
            />
            {!isPreview && <SoldTodayLine showLink />}
          </div>

          {/* 1. How am I doing? */}
          <Section id="summary" question={t("home.qSummary")}>
            <PortfolioSummaryCards summary={activeSummary} loading={initialLoad} />
            {!isPreview && <RealizedStrip />}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
              <div className="min-w-0 lg:col-span-3">
                <PortfolioValueTrendChart summary={activeSummary} ready={!isLoading} />
              </div>
              <div className="min-w-0 lg:col-span-2">
                <ReturnVsMarket performance={riskData?.performance} loading={!isPreview && risk.isLoading} />
              </div>
            </div>
          </Section>

          {/* 2. What do I own? */}
          <Section id="holdings-overview" question={t("home.qHoldings")}>
            <section id="holdings" className="space-y-2">
              <SectionHeading title={t("home.holdingsTitle")} route="/" section="holdings" />
              <HoldingsTable holdings={activeHoldings} dividendFiscalYear={dividendFiscalYear} onDividendFiscalYearChange={setDividendFiscalYear} />
            </section>
            <section id="sector-allocation" className="scroll-mt-20">
              <ReturnAttributionCard attribution={attribution} loading={initialLoad} />
            </section>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <SectorAllocationChart data={activeSectorData} loading={initialLoad} />
              <TopHoldingsBars holdings={activeHoldings} loading={initialLoad} />
            </div>
          </Section>

          {/* 3. What should I look at? */}
          <Section id="attention" question={t("home.qAttention")} hint={t("home.hintAttention")}>
            <div className="space-y-4">
              {!isPreview && <DueThesisReviews />}
              {!isPreview && <NeedsAttentionQueue />}
              <div className="space-y-2">
                {!isPreview && risk.isLoading ? (
                  <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                    <Skeleton className="h-20 w-full" />
                    <Skeleton className="h-20 w-full" />
                  </div>
                ) : !isPreview && risk.isError ? (
                  <div className="surface flex items-start gap-2 p-4 text-sm leading-relaxed text-muted-foreground">
                    <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
                    <span>{t("home.riskUnavailable")}</span>
                  </div>
                ) : (
                  <FindingsList findings={riskData?.findings ?? []} limit={5} layout="grid" />
                )}
                <Link to="/risk" className="inline-flex min-h-[44px] items-center gap-1 text-sm font-medium text-primary hover:underline sm:min-h-0">
                  {t("home.fullRisk")} <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
              <PortfolioHealthScore holdings={activeHoldings} />
            </div>
          </Section>

          {/* Drill-down */}
          <Section id="details" question={t("home.qDetails")} hint={t("home.hintDetails")}>
            <div className="space-y-4">
              {!isPreview && (
                <section id="sold" className="space-y-2">
                  <SectionHeading title={t("realized.tableTitle")} hint={t("realized.tableHint")} route="/" section="sold" />
                  <SoldSharesTable />
                </section>
              )}
              <section id="watchlist" className="space-y-2">
                <SectionHeading title={t("home.watchlistTitle")} route="/" section="watchlist" />
                <WatchlistTable />
              </section>
              <PerformanceChart holdings={activeHoldings} />
              <TopPerformers topPerformers={activeTopPerformers} worstPerformers={activeWorstPerformers} />
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
                <section className="min-w-0 space-y-2 lg:col-span-2" id="news">
                  <SectionHeading title={t("home.newsTitle")} route="/" section="news" />
                  <PortfolioNewsFeed holdings={activeHoldings} />
                </section>
                <DividendSummaryCard holdings={activeHoldings} />
              </div>
              <section id="ai">
                <AIRecommendations holdings={activeHoldings} summary={activeSummary} apiKey={apiKey} />
              </section>
            </div>
          </Section>

          <Footer apiKey={apiKey} onApiKeyChange={handleApiKeyChange} />
        </main>
      )}

      <AIChatbot holdings={activeHoldings} summary={activeSummary} />
    </div>
  );
};

export default Index;
