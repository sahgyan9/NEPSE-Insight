import { useMemo, type ReactNode } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowDown, ArrowUp, ChartColumn, Gift, Minus, TriangleAlert } from "lucide-react";
import { Header } from "@/components/Header";
import { Footer } from "@/components/Footer";
import { AIChatbot } from "@/components/AIChatbot";
import { Explain } from "@/components/Explain";
import { Tile } from "@/components/PortfolioSummaryCards";
import { SectionHeading } from "@/components/SectionHeading";
import { Big, withAmount } from "@/components/simple/PlainSummary";
import { SipEntryDialog } from "@/components/sip/SipEntryDialog";
import { SipPassbook } from "@/components/sip/SipPassbook";
import { SipRemoveEntry } from "@/components/sip/SipRemoveEntry";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ChartCard, CHART, TooltipBox, axisLine, axisTick, gridProps } from "@/components/charts";
import { usePortfolioAnalytics } from "@/hooks/usePortfolio";
import { useApiKey } from "@/hooks/useApiKey";
import { useViewMode } from "@/hooks/useViewMode";
import { useSipData, type SipFund, type SipRow } from "@/services/sipApi";
import { currencyPrefix, fmtDate, fmtMoney, fmtMonthYear, fmtPercent } from "@/i18n/format";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

/** A NAV older than this is marked, because the value shown rests on it. */
const OLD_NAV_DAYS = 7;

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const fmtNav = (v: number | null | undefined) => (isNum(v) ? `${currencyPrefix()} ${v.toFixed(2)}` : "-");
const fmtUnits = (v: number | null | undefined) =>
  isNum(v) ? v.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : "-";
const fmtFracSigned = (v: number | null | undefined) => (isNum(v) ? fmtPercent(v * 100, 1) : "-");
const toneOf = (v: number | null | undefined) =>
  !isNum(v) || v === 0 ? "" : v > 0 ? "text-success" : "text-destructive";
const tileTone = (v: number | null | undefined) => (!isNum(v) || v === 0 ? "neutral" : v > 0 ? "gain" : "loss");

/** Instalments as stacked rows: used on phones and for the short list in the simple view. */
const RowList = ({ rows, onChanged }: { rows: SipRow[]; onChanged: () => void }) => {
  const { t } = useT();
  return (
    <ul className="divide-y divide-border">
      {rows.map((r, i) => (
        <li key={`${r.date}-${i}`} className="flex items-start justify-between gap-3 py-2.5 text-sm">
          <div className="min-w-0">
            <p className="font-medium">{fmtDate(r.date)}</p>
            <p className="text-xs text-muted-foreground">
              {t(`sip.kind_${r.kind}`)}
              {isNum(r.navPaid) && ` · ${t("sip.rowNav", { nav: fmtNav(r.navPaid) })}`}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <p className="font-mono">{r.kind === "dividend_units" ? t("sip.noCash") : fmtMoney(r.amount)}</p>
            <p className="text-xs text-muted-foreground">{t("sip.rowUnits", { units: fmtUnits(r.units) })}</p>
            {r.id && <SipRemoveEntry row={r} onChanged={onChanged} />}
          </div>
        </li>
      ))}
    </ul>
  );
};

const RowTable = ({ rows, onChanged }: { rows: SipRow[]; onChanged: () => void }) => {
  const { t } = useT();
  const removable = rows.some((r) => r.id);
  return (
    <div className="max-h-[520px] overflow-auto rounded-md border border-border">
      <table className="w-full text-sm">
        <thead className="sticky top-0 z-10 bg-muted text-xs text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 text-left font-medium">{t("sip.colDate")}</th>
            <th scope="col" className="px-3 py-2 text-left font-medium">{t("sip.colKind")}</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{t("sip.colAmount")}</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{t("sip.colNavPaid")}</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{t("sip.colUnits")}</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{t("sip.colSince")}</th>
            {removable && <th scope="col" className="w-12"><span className="sr-only">{t("common.remove")}</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((r, i) => (
            <tr key={`${r.date}-${i}`}>
              <td className="whitespace-nowrap px-3 py-2">{fmtDate(r.date)}</td>
              <td className="px-3 py-2 text-muted-foreground">{t(`sip.kind_${r.kind}`)}</td>
              <td className="px-3 py-2 text-right font-mono">
                {r.kind === "dividend_units" ? <span className="font-sans text-muted-foreground">{t("sip.noCash")}</span> : fmtMoney(r.amount)}
              </td>
              <td className="px-3 py-2 text-right font-mono">{isNum(r.navPaid) ? r.navPaid.toFixed(2) : "-"}</td>
              <td className="px-3 py-2 text-right font-mono">{fmtUnits(r.units)}</td>
              <td className={cn("px-3 py-2 text-right font-mono", toneOf(r.navChange))}>{fmtFracSigned(r.navChange)}</td>
              {removable && <td className="px-1 text-right">{r.id && <SipRemoveEntry row={r} onChanged={onChanged} />}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

const NavPaidChart = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  const data = useMemo(() => {
    const byDate = new Map<string, number>();
    for (const r of fund.rows) if (r.kind === "instalment" && isNum(r.navPaid)) byDate.set(r.date, r.navPaid);
    return [...byDate].map(([date, navPaid]) => ({ date, navPaid }));
  }, [fund]);

  return (
    <ChartCard
      title={t("sip.chartTitle")}
      subtitle={isNum(fund.nav) ? t("sip.chartSub", { nav: fmtNav(fund.nav) }) : undefined}
      empty={data.length < 2}
      emptyMessage={t("sip.chartEmpty")}
      height={260}
    >
      <div className="h-[260px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid {...gridProps} />
            <XAxis dataKey="date" tick={axisTick} axisLine={axisLine} tickLine={false} minTickGap={48} tickFormatter={(v) => fmtMonthYear(String(v))} />
            <YAxis width={44} tick={axisTick} axisLine={false} tickLine={false} domain={["auto", "auto"]} tickFormatter={(v) => Number(v).toFixed(1)} />
            <Tooltip
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <TooltipBox
                    title={fmtDate(String(label))}
                    rows={[{ label: t("sip.chartNavPaid"), value: fmtNav(payload[0].value as number), color: CHART.accent }]}
                  />
                ) : null
              }
            />
            {isNum(fund.nav) && <ReferenceLine y={fund.nav} stroke={CHART.market} strokeDasharray="4 3" ifOverflow="extendDomain" />}
            <Line type="monotone" dataKey="navPaid" stroke={CHART.accent} strokeWidth={2} dot={{ r: 2.5 }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
};

/** One quiet line above the page, like Overview's price line: which NAV the figures rest on. */
const NavLine = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  if (!isNum(fund.nav) || !fund.navDate) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-warning">
        <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        {t("sip.navUnavailable")}
      </p>
    );
  }
  const old = (Date.now() - new Date(fund.navDate).getTime()) / 86_400_000 > OLD_NAV_DAYS;
  return (
    <p className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span className={cn("flex items-center gap-1.5", old && "text-warning")}>
        {old && <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
        {t("sip.navAsOf", { date: fmtDate(fund.navDate) })}
      </span>
      <span>
        {t("sip.rowNav", { nav: fmtNav(fund.nav) })}
        {isNum(fund.navChange) && (
          <span className={cn("ml-1.5", toneOf(fund.navChange))}>
            {`${fund.navChange > 0 ? "+" : ""}${fund.navChange.toFixed(2)}`}
            {isNum(fund.navChangePct) && ` (${fmtPercent(fund.navChangePct, 2)})`}
          </span>
        )}
      </span>
    </p>
  );
};

/** Shown in place of the profit while the entries do not yet explain all the units held. */
const MissingEntries = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  if (!isNum(fund.missingUnits)) return null;
  return (
    <p className="flex items-start gap-2 text-sm leading-relaxed">
      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
      {t("sip.missingEntries", { have: fmtUnits(fund.statementUnits), held: fmtUnits(fund.units) })}
    </p>
  );
};

const FundName = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  return (
    <span className="text-sm text-muted-foreground">
      {fund.name} <span className="font-mono text-xs">{fund.symbol}</span>{" "}
      <Explain title={fund.name} text={t("sip.fundKind")} />
    </span>
  );
};

/** "18 of 33 instalments are worth more now", or nothing when the NAV paid is not known. */
const usePassbookHint = (fund: SipFund): string | undefined => {
  const { t } = useT();
  const compared = fund.rows.filter((r) => r.kind === "instalment" && isNum(r.navChange));
  if (compared.length === 0) return undefined;
  const up = compared.filter((r) => (r.navChange as number) > 0).length;
  return t("sip.bookHint", { up, count: compared.length });
};

/** Simple view: the same sentences, sizes and arrow as Overview's "How am I doing?" card. */
const SipSentences = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  const gain = fund.gain;
  const dir = !isNum(gain) || Math.abs(gain) < 1 ? "flat" : gain > 0 ? "up" : "down";
  const DirIcon = dir === "up" ? ArrowUp : dir === "down" ? ArrowDown : Minus;
  const tone = dir === "up" ? "text-success" : dir === "down" ? "text-destructive" : "text-muted-foreground";

  return (
    <div className="surface space-y-4 p-4 sm:p-5">
      <p className="text-base leading-relaxed">
        {withAmount(
          t(fund.instalmentCount === 1 ? "sip.paidSentenceOne" : "sip.paidSentence", { count: fund.instalmentCount }),
          <Big>{fmtMoney(fund.totalPaid)}</Big>,
        )}{" "}
        <Explain
          title={t("sip.paid")}
          text={t("sip.paidExplain", { amount: fmtMoney(fund.usualAmount) })}
          className="h-6 w-6"
        />
      </p>

      {isNum(fund.value) ? (
        <>
          <p className="text-base leading-relaxed">
            {withAmount(t("simple.worthSentence"), <Big>{fmtMoney(fund.value)}</Big>)}{" "}
            <Explain
              title={t("sip.value")}
              text={t("sip.valueExplain", { units: fmtUnits(fund.units), nav: fmtNav(fund.nav) })}
              className="h-6 w-6"
            />
          </p>
          {isNum(gain) && (
            <div className="flex items-start gap-2">
              <span
                className={cn("mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-muted", tone)}
                aria-hidden="true"
              >
                <DirIcon className="h-4 w-4" />
              </span>
              <p className="text-base leading-relaxed">
                {withAmount(
                  t(dir === "up" ? "simple.upSentence" : dir === "down" ? "simple.downSentence" : "simple.flatSentence", {
                    percent: fmtPercent(Math.abs((fund.gainPct ?? 0) * 100), 1, false),
                  }),
                  <Big className={tone}>{fmtMoney(Math.abs(gain))}</Big>,
                )}{" "}
                <Explain title={t("sip.gain")} text={t("sip.gainExplain")} className="h-6 w-6" />
              </p>
            </div>
          )}
          <MissingEntries fund={fund} />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">{t("sip.noValue")}</p>
      )}

      <div className="space-y-1 border-t border-border pt-3 text-sm leading-relaxed">
        {!isNum(fund.missingUnits) && (
          <p>
            {isNum(fund.yearlyReturn)
              ? t("sip.yearlySentence", { percent: fmtFracSigned(fund.yearlyReturn) })
              : t("sip.yearlyNA")}{" "}
            <Explain title={t("sip.yearly")} text={t("sip.yearlyExplain")} className="h-6 w-6" />
          </p>
        )}
        <p className="text-muted-foreground">{t("sip.feeNote")}</p>
      </div>
    </div>
  );
};

/** Simple view: one line for units received as dividend. Hidden when there are none. */
const DividendLine = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  if (fund.dividendUnits <= 0) return null;
  // The bought units alone are at a loss: say so, or the passbook's arrows seem to contradict the gain.
  const carriesGain = isNum(fund.gain) && isNum(fund.dividendValue) && fund.gain >= 1 && fund.dividendValue > fund.gain;
  return (
    <div className="surface flex items-start gap-2 p-4 text-base leading-relaxed">
      <Gift className="mt-1 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
      <p>
        {isNum(fund.dividendValue)
          ? withAmount(
              t("sip.dividendSentence", { units: fmtUnits(fund.dividendUnits) }),
              <span className="whitespace-nowrap font-mono font-semibold">{fmtMoney(fund.dividendValue)}</span>,
            )
          : t("sip.monthDividend", { units: fmtUnits(fund.dividendUnits) })}{" "}
        <Explain title={t("sip.divTitle")} text={t("sip.divNote")} className="h-6 w-6" />
        {carriesGain && <span className="block text-sm text-muted-foreground">{t("sip.dividendCarries")}</span>}
      </p>
    </div>
  );
};

const Block = ({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) => (
  <section className="space-y-3">
    <div>
      <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
      {hint && <p className="mt-0.5 text-sm leading-relaxed text-muted-foreground">{hint}</p>}
    </div>
    {children}
  </section>
);

interface FundViewProps {
  fund: SipFund;
  /** Button that opens the entry form; nothing when the portfolio service cannot save entries */
  addButton: ReactNode;
  onChanged: () => void;
}

const SimpleFund = ({ fund, addButton }: FundViewProps) => {
  const { t } = useT();
  return (
    <div className="space-y-8">
      <section className="space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold tracking-tight">{t("sip.title")}</h1>
            <FundName fund={fund} />
          </div>
          {addButton}
        </div>
        <SipSentences fund={fund} />
        <DividendLine fund={fund} />
      </section>
      <Block title={t("sip.bookTitle")} hint={usePassbookHint(fund)}>
        <SipPassbook fund={fund} />
      </Block>
    </div>
  );
};

const Detail = ({ label, value, note }: { label: ReactNode; value: string; note?: string }) => (
  <div className="py-2.5">
    <div className="flex items-baseline justify-between gap-3 text-sm">
      <dt className="flex items-center gap-1 text-muted-foreground">{label}</dt>
      <dd className="text-right font-mono font-medium">{value}</dd>
    </div>
    {note && <p className="mt-0.5 text-xs text-muted-foreground">{note}</p>}
  </div>
);

/** Unit details and dividends beside the chart in the advanced view. */
const UnitDetails = ({ fund }: { fund: SipFund }) => {
  const { t } = useT();
  const unitsDiffer = isNum(fund.dematUnits) && !isNum(fund.missingUnits) && Math.abs(fund.statementUnits - fund.dematUnits) >= 0.01;
  return (
    <section className="surface h-full p-4 sm:p-5">
      <h3 className="text-sm font-semibold sm:text-base">{t("sip.detailsTitle")}</h3>
      <dl className="mt-1 divide-y divide-border">
        <Detail
          label={
            <>
              {t("sip.unitsHeld")}
              {unitsDiffer && (
                <Explain
                  title={t("sip.unitsHeld")}
                  text={t("sip.unitsNote", { demat: fmtUnits(fund.dematUnits), statement: fmtUnits(fund.statementUnits) })}
                />
              )}
            </>
          }
          value={fmtUnits(fund.units)}
        />
        <Detail
          label={
            <>
              {t("sip.avgCost")}
              <Explain title={t("sip.avgCost")} text={t("sip.avgCostExplain")} />
            </>
          }
          value={fmtNav(fund.avgCost)}
        />
        {isNum(fund.lowestNavPaid) && isNum(fund.highestNavPaid) && (
          <Detail label={t("sip.navRange")} value={`${fund.lowestNavPaid.toFixed(2)} - ${fund.highestNavPaid.toFixed(2)}`} />
        )}
        {fund.dividends.map((d, i) => (
          <Detail
            key={`${d.date}-${i}`}
            label={
              <>
                {d.fiscalYear ? t("sip.divFy", { fy: d.fiscalYear }) : t("sip.divTitle")}
                <Explain title={t("sip.divTitle")} text={t("sip.divNote")} />
              </>
            }
            value={t("sip.rowUnits", { units: fmtUnits(d.units) })}
            note={[
              t("sip.divCredited", { date: fmtDate(d.date) }),
              isNum(d.declaredPercent) && t("sip.divDeclared", { pct: d.declaredPercent }),
              isNum(d.valueNow) && t("sip.monthWorth", { amount: fmtMoney(d.valueNow) }),
            ]
              .filter(Boolean)
              .join(" · ")}
          />
        ))}
      </dl>
      <p className="border-t border-border pt-3 text-xs leading-relaxed text-muted-foreground">{t("sip.feeNote")}</p>
    </section>
  );
};

const AdvancedFund = ({ fund, addButton, onChanged }: FundViewProps) => {
  const { t } = useT();
  const newestFirst = useMemo(() => [...fund.rows].reverse(), [fund]);
  return (
    <div className="space-y-8">
      <section className="space-y-3">
        <div>
          <SectionHeading as="h1" title={t("sip.title")} route="/sip">
            {addButton}
          </SectionHeading>
          <FundName fund={fund} />
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Tile label={t("sip.paid")} value={fmtMoney(fund.totalPaid)} sub={fund.instalmentCount === 1 ? t("sip.monthOne") : t("sip.paidNote", { count: fund.instalmentCount, amount: fmtMoney(fund.usualAmount) })} />
          <Tile label={t("sip.value")} value={fmtMoney(fund.value)} sub={isNum(fund.value) ? t("sip.valueNote", { units: fmtUnits(fund.units), nav: fmtNav(fund.nav) }) : t("sip.navUnavailable")} />
          <Tile label={t("sip.gain")} value={isNum(fund.gain) ? `${fund.gain > 0 ? "+" : ""}${fmtMoney(fund.gain)}` : "-"} sub={isNum(fund.gainPct) ? fmtFracSigned(fund.gainPct) : undefined} tone={tileTone(fund.gain)} />
          <Tile
            label={
              <span className="inline-flex items-center gap-1">
                {t("sip.yearly")}
                <Explain title={t("sip.yearly")} text={t("sip.yearlyExplain")} />
              </span>
            }
            value={fmtFracSigned(fund.yearlyReturn)}
            sub={isNum(fund.missingUnits) ? undefined : t(isNum(fund.yearlyReturn) ? "sip.yearlyNote" : "sip.yearlyNA")}
            tone={tileTone(fund.yearlyReturn)}
          />
        </div>
        <MissingEntries fund={fund} />
      </section>

      <section className="space-y-3">
        <SectionHeading title={t("sip.bookTitle")} hint={usePassbookHint(fund)} route="/sip" section="passbook" />
        <SipPassbook fund={fund} />
      </section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
        <div className="min-w-0 lg:col-span-3">
          <NavPaidChart fund={fund} />
        </div>
        <div className="min-w-0 lg:col-span-2">
          <UnitDetails fund={fund} />
        </div>
      </div>

      <section className="space-y-3">
        <SectionHeading title={t("sip.allTitle", { count: fund.rows.length })} hint={t("sip.keepStatements")} route="/sip" section="rows" />
        <div className="surface px-4 md:hidden">
          <RowList rows={newestFirst} onChanged={onChanged} />
        </div>
        <div className="hidden md:block">
          <RowTable rows={newestFirst} onChanged={onChanged} />
        </div>
      </section>
    </div>
  );
};

const SipPage = () => {
  const { t } = useT();
  const { isSimple, setMode } = useViewMode();
  const { apiKey, setApiKey } = useApiKey();
  const { holdings, summary, isLoading: portfolioLoading, refetch } = usePortfolioAnalytics();
  const q = useSipData();
  const funds = q.data?.funds ?? [];
  const supported = q.data?.supported ?? [];
  const savedRows = Object.fromEntries(funds.map((f) => [f.symbol, f.rows]));

  const handleRefresh = async () => {
    await Promise.all([refetch(), q.refetch()]);
  };

  const showFull = () => {
    setMode("advanced");
    window.scrollTo({ top: 0 });
  };

  return (
    <div className="min-h-screen bg-background">
      <Header onRefresh={handleRefresh} isRefreshing={portfolioLoading || q.isFetching} />

      <main className="container space-y-6 px-4 py-6">
        <div className={cn("space-y-6", isSimple && "mx-auto w-full max-w-[640px] leading-relaxed")}>
          {funds.length === 0 && <h1 className="text-lg font-semibold tracking-tight">{t("sip.title")}</h1>}

          {q.isLoading && (
            <div className="surface space-y-4 p-4 sm:p-5" aria-busy="true">
              <Skeleton className="h-8 w-3/4" />
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="h-8 w-4/5" />
            </div>
          )}

          {q.isError && (
            <div className="surface flex items-start gap-2 p-4 text-sm" role="alert">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
              <div>
                <p className="font-medium">{t("sip.errTitle")}</p>
                <p className="leading-relaxed text-muted-foreground">
                  {(q.error as Error)?.message}. {t("sip.errHelp")}
                </p>
                <Button size="sm" variant="outline" className="mt-2 h-10 sm:h-9" onClick={() => q.refetch()}>
                  {t("common.retry")}
                </Button>
              </div>
            </div>
          )}

          {q.isSuccess && funds.length === 0 && (
            <div className="surface space-y-3 p-4 text-base leading-relaxed sm:p-5">
              <div>
                <p className="font-medium">{t("sip.emptyTitle")}</p>
                <p className="text-sm text-muted-foreground">{t("sip.emptyBody")}</p>
              </div>
              {supported.length > 0 && (
                <>
                  <SipEntryDialog funds={supported} symbol={supported[0].symbol} savedRows={{}} onChanged={handleRefresh} first />
                  <p className="text-xs text-muted-foreground">
                    {t("sip.supportedCount", { count: supported.length })}{" "}
                    <Explain title={t("sip.supportedTitle")} text={supported.map((s) => s.name).join(", ")} />
                  </p>
                </>
              )}
            </div>
          )}

          {funds.map((fund) => {
            const FundView = isSimple ? SimpleFund : AdvancedFund;
            return (
              <div key={fund.symbol} className="space-y-6">
                <NavLine fund={fund} />
                <FundView
                  fund={fund}
                  onChanged={handleRefresh}
                  addButton={
                    supported.length > 0 && (
                      <SipEntryDialog funds={supported} symbol={fund.symbol} savedRows={savedRows} onChanged={handleRefresh} />
                    )
                  }
                />
              </div>
            );
          })}

          {funds.length > 0 && isSimple && (
            <div className="space-y-4 border-t border-border pt-6">
              <Button variant="outline" className="h-12 w-full text-base" onClick={showFull}>
                <ChartColumn className="mr-2 h-4 w-4" aria-hidden="true" />
                {t("sip.showFull")}
              </Button>
              <p className="text-center text-xs leading-relaxed text-muted-foreground">{t("common.notAdvice")}</p>
            </div>
          )}
        </div>

        <Footer apiKey={apiKey} onApiKeyChange={setApiKey} />
      </main>

      <AIChatbot holdings={holdings} summary={summary} />
    </div>
  );
};

export default SipPage;
