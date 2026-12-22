import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ChevronsUpDown, Info } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartCard, TooltipBox, axisLine, axisTick, makeSectorColorer, CHART } from "@/components/charts";
import { Keys } from "@/components/Kbd";
import { Tooltip as UiTooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { PortfolioAttribution, SectorHoldingSummary } from "@/lib/attribution";
import { sectorLabel } from "@/lib/findingText";
import { shortcutForSection } from "@/lib/shortcuts";
import { useT } from "@/i18n";
import { fmtMoney, fmtMoneyCompact, fmtPercent } from "@/i18n/format";
import { cn } from "@/lib/utils";

interface Props {
  attribution: PortfolioAttribution;
  loading?: boolean;
}

type GroupMode = "sector" | "holding";
type ViewMode = "table" | "chart";
type SortKey = "label" | "moneyAllocation" | "costWeight" | "returnPercent" | "returnContribution" | "shareOfReturn";

interface AttributionDisplayRow {
  id: string;
  label: string;
  subLabel?: string;
  sector: string;
  count?: number;
  sectorHoldings?: SectorHoldingSummary[];
  currentValue: number;
  totalCost: number;
  gainLoss: number;
  moneyAllocation: number;
  costWeight: number;
  returnPercent: number;
  returnContribution: number;
  shareOfReturn: number;
  isHolding: boolean;
}

const toneOf = (v: number): string => (v > 0 ? "text-success" : v < 0 ? "text-destructive" : "text-muted-foreground");

const SegmentedToggle = <T extends string>({
  value,
  options,
  onChange,
  ariaLabel,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (next: T) => void;
  ariaLabel: string;
}) => (
  <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5 text-xs" role="group" aria-label={ariaLabel}>
    {options.map((opt) => {
      const active = opt.value === value;
      return (
        <button
          key={opt.value}
          type="button"
          onClick={() => onChange(opt.value)}
          className={cn(
            "rounded px-2.5 py-1 font-medium transition-colors",
            active ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
          )}
        >
          {opt.label}
        </button>
      );
    })}
  </div>
);

/**
 * Full-width portfolio return attribution card showing Money Allocation alongside
 * Cost Weight, Return, Return Contribution, and Share of Total Return by sector or holding.
 */
export const ReturnAttributionCard = ({ attribution, loading }: Props) => {
  const { t } = useT();
  const [group, setGroup] = useState<GroupMode>("sector");
  const [view, setView] = useState<ViewMode>("table");
  const [sort, setSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({
    key: "returnContribution",
    dir: "desc",
  });

  const color = useMemo(
    () => makeSectorColorer(attribution.sectors.map((s) => s.sector)),
    [attribution.sectors]
  );

  const rows = useMemo<AttributionDisplayRow[]>(() => {
    const base: AttributionDisplayRow[] =
      group === "sector"
        ? attribution.sectors.map((s) => ({
            id: s.sector,
            label: sectorLabel(s.sector),
            sector: s.sector,
            count: s.holdingsCount,
            sectorHoldings: s.holdings,
            currentValue: s.currentValue,
            totalCost: s.totalCost,
            gainLoss: s.gainLoss,
            moneyAllocation: s.moneyAllocation,
            costWeight: s.costWeight,
            returnPercent: s.returnPercent,
            returnContribution: s.returnContribution,
            shareOfReturn: s.shareOfReturn,
            isHolding: false,
          }))
        : attribution.holdings.map((h) => ({
            id: h.scrip,
            label: h.scrip,
            subLabel: sectorLabel(h.sector),
            sector: h.sector,
            currentValue: h.currentValue,
            totalCost: h.totalCost,
            gainLoss: h.gainLoss,
            moneyAllocation: h.moneyAllocation,
            costWeight: h.costWeight,
            returnPercent: h.returnPercent,
            returnContribution: h.returnContribution,
            shareOfReturn: h.shareOfReturn,
            isHolding: true,
          }));

    const { key, dir } = sort;
    return [...base].sort((a, b) => {
      const cmp = key === "label" ? a.label.localeCompare(b.label) : a[key] - b[key];
      return dir === "asc" ? cmp : -cmp;
    });
  }, [attribution, group, sort]);

  const toggleSort = (key: SortKey) =>
    setSort((prev) =>
      prev.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : { key, dir: key === "label" ? "asc" : "desc" }
    );

  const topDriver = group === "sector" ? attribution.sectors[0] : attribution.holdings[0];
  const subtitle = topDriver
    ? t("home.attrSubtitle", {
        top: "sector" in topDriver && !("scrip" in topDriver) ? sectorLabel(topDriver.sector) : topDriver.scrip,
        contrib: fmtPercent(topDriver.returnContribution, 2),
        total: fmtPercent(attribution.totalReturnPercent, 2),
      })
    : undefined;

  const cols: { key: SortKey; label: string; align?: "right"; tip?: string }[] = [
    { key: "label", label: group === "sector" ? t("home.attrColSector") : t("home.attrColHolding") },
    { key: "moneyAllocation", label: t("home.attrColAllocation"), align: "right", tip: t("home.attrColAllocationTip") },
    { key: "costWeight", label: t("home.attrColCostWeight"), align: "right", tip: t("home.attrColCostWeightTip") },
    { key: "returnPercent", label: t("home.attrColReturn"), align: "right" },
    { key: "returnContribution", label: t("home.attrColContrib"), align: "right" },
    { key: "shareOfReturn", label: t("home.attrColShare"), align: "right" },
  ];

  const chartData = useMemo(
    () =>
      [...rows]
        .sort((a, b) => b.returnContribution - a.returnContribution)
        .map((r) => ({ ...r, name: r.label })),
    [rows]
  );

  const sc = shortcutForSection("/", "sector-allocation");

  return (
    <ChartCard
      title={t("home.attrTitle")}
      subtitle={subtitle}
      loading={loading}
      empty={rows.length === 0}
      emptyMessage={t("home.chartEmpty")}
      height={240}
      footer={t("home.attrFooter")}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedToggle<GroupMode>
            value={group}
            onChange={setGroup}
            ariaLabel="Attribution grouping"
            options={[
              { value: "sector", label: t("home.attrBySector") },
              { value: "holding", label: t("home.attrByHolding") },
            ]}
          />
          <SegmentedToggle<ViewMode>
            value={view}
            onChange={setView}
            ariaLabel="Attribution view"
            options={[
              { value: "table", label: t("home.attrViewTable") },
              { value: "chart", label: t("home.attrViewChart") },
            ]}
          />
          {sc && <Keys keys={sc.keys} className="hidden lg:inline-flex" />}
        </div>
      }
    >
      {view === "chart" ? (
        <div style={{ height: Math.max(240, chartData.length * 28 + 36) }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} layout="vertical" margin={{ top: 4, right: 20, left: 4, bottom: 4 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART.grid} />
              <XAxis
                type="number"
                tick={axisTick}
                axisLine={axisLine}
                tickLine={false}
                tickFormatter={(v) => `${v > 0 ? "+" : ""}${Number(v).toFixed(1)}%`}
              />
              <YAxis
                type="category"
                dataKey="name"
                width={group === "sector" ? 128 : 64}
                tick={{ ...axisTick, fill: CHART.text }}
                axisLine={false}
                tickLine={false}
              />
              <ReferenceLine x={0} stroke={CHART.axis} strokeWidth={1} />
              <Tooltip
                cursor={{ fill: CHART.cursor }}
                content={({ active, payload }) => {
                  if (!active || !payload?.length) return null;
                  const row = payload[0].payload as AttributionDisplayRow;
                  return (
                    <TooltipBox
                      title={row.subLabel ? `${row.label} · ${row.subLabel}` : row.label}
                      rows={[
                        { label: t("home.attrColAllocation"), value: `${fmtMoney(row.currentValue)} (${row.moneyAllocation.toFixed(1)}%)`, color: color(row.sector) },
                        { label: t("home.attrColCostWeight"), value: `${fmtMoney(row.totalCost)} (${row.costWeight.toFixed(2)}%)` },
                        { label: t("home.attrColReturn"), value: fmtPercent(row.returnPercent, 2) },
                        { label: t("home.attrColGain"), value: fmtMoney(row.gainLoss) },
                        { label: t("home.attrColContrib"), value: fmtPercent(row.returnContribution, 2) },
                        { label: t("home.attrColShare"), value: `${row.shareOfReturn.toFixed(2)}%` },
                      ]}
                      footer={
                        row.sectorHoldings && row.sectorHoldings.length > 0
                          ? row.sectorHoldings.map((sh) => sh.scrip).join(", ")
                          : undefined
                      }
                    />
                  );
                }}
              />
              <Bar dataKey="returnContribution" radius={[0, 3, 3, 0]} isAnimationActive={false}>
                {chartData.map((entry) => (
                  <Cell key={entry.id} fill={entry.returnContribution >= 0 ? CHART.gain : CHART.loss} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <>
          {/* Mobile cards */}
          <ul className="space-y-2 md:hidden" aria-label={t("home.attrTitle")}>
            {rows.map((r) => (
              <li key={r.id} className="rounded-md border border-border bg-card p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: color(r.sector) }} />
                    <div className="min-w-0">
                      {r.isHolding ? (
                        <Link to={`/quarterly?symbol=${r.id}`} className="font-semibold hover:underline">
                          {r.label}
                        </Link>
                      ) : (
                        <span className="font-semibold">
                          {r.label}
                          {r.count !== undefined && <span className="ml-1 text-xs font-normal text-muted-foreground">({r.count})</span>}
                        </span>
                      )}
                      {r.subLabel && <p className="truncate text-xs text-muted-foreground">{r.subLabel}</p>}
                      {r.sectorHoldings && r.sectorHoldings.length > 0 && (
                        <p className="truncate text-xs text-muted-foreground">
                          {r.sectorHoldings.map((sh) => sh.scrip).join(", ")}
                        </p>
                      )}
                    </div>
                  </div>
                  <span className={cn("font-mono text-sm font-semibold", toneOf(r.returnContribution))}>
                    {fmtPercent(r.returnContribution, 2)}
                  </span>
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
                  <div className="flex justify-between gap-2">
                    <dt className="text-muted-foreground">{t("home.attrColAllocation")}</dt>
                    <dd className="font-mono">{fmtMoneyCompact(r.currentValue)} ({r.moneyAllocation.toFixed(1)}%)</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-muted-foreground">{t("home.attrColCostWeight")}</dt>
                    <dd className="font-mono">{fmtMoneyCompact(r.totalCost)} ({r.costWeight.toFixed(2)}%)</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-muted-foreground">{t("home.attrColReturn")}</dt>
                    <dd className={cn("font-mono", toneOf(r.returnPercent))}>{fmtPercent(r.returnPercent, 2)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-muted-foreground">{t("home.attrColShare")}</dt>
                    <dd className="font-mono">{r.shareOfReturn.toFixed(1)}%</dd>
                  </div>
                </dl>
              </li>
            ))}
          </ul>

          {/* Desktop table */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-foreground">
                  {cols.map((col) => {
                    const active = sort.key === col.key;
                    return (
                      <th
                        key={col.key}
                        className={cn("pb-2.5 font-medium whitespace-nowrap", col.align === "right" ? "text-right pl-4" : "text-left pr-4")}
                      >
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => toggleSort(col.key)}
                            className={cn(
                              "inline-flex items-center gap-1 hover:text-foreground",
                              active && "text-foreground"
                            )}
                          >
                            <span>{col.label}</span>
                            {active ? (
                              sort.dir === "asc" ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />
                            ) : (
                              <ChevronsUpDown className="h-3 w-3 opacity-40" />
                            )}
                          </button>
                          {col.tip && (
                            <UiTooltip delayDuration={150}>
                              <TooltipTrigger asChild>
                                <button
                                  type="button"
                                  aria-label={col.label}
                                  className="inline-flex items-center text-muted-foreground hover:text-foreground"
                                >
                                  <Info className="h-3.5 w-3.5" />
                                </button>
                              </TooltipTrigger>
                              <TooltipContent side="top" className="max-w-xs text-xs font-normal leading-relaxed">
                                {col.tip}
                              </TooltipContent>
                            </UiTooltip>
                          )}
                        </div>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {rows.map((r) => (
                  <tr key={r.id} className="hover:bg-muted/30">
                    <td className="py-2 pr-4">
                      <div className="flex items-center gap-2">
                        <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: color(r.sector) }} />
                        {r.isHolding ? (
                          <Link to={`/quarterly?symbol=${r.id}`} className="font-medium hover:underline">
                            {r.label}
                          </Link>
                        ) : r.sectorHoldings && r.sectorHoldings.length > 0 ? (
                          <UiTooltip delayDuration={120}>
                            <TooltipTrigger asChild>
                              <button
                                type="button"
                                className="inline-flex cursor-help items-center gap-1.5 text-left font-medium hover:underline"
                              >
                                <span>{r.label}</span>
                                <span className="text-xs font-normal text-muted-foreground">({r.count})</span>
                              </button>
                            </TooltipTrigger>
                            <TooltipContent side="right" className="w-64 p-2.5 text-xs">
                              <p className="mb-1.5 font-semibold text-foreground">
                                {r.label} ({r.count})
                              </p>
                              <ul className="space-y-1">
                                {r.sectorHoldings.map((sh) => (
                                  <li key={sh.scrip} className="flex items-center justify-between gap-3">
                                    <span className="font-medium text-foreground">{sh.scrip}</span>
                                    <span className="font-mono text-muted-foreground">{fmtMoneyCompact(sh.currentValue)}</span>
                                    <span className={cn("font-mono font-medium", toneOf(sh.returnContribution))}>
                                      {fmtPercent(sh.returnContribution, 2)}
                                    </span>
                                  </li>
                                ))}
                              </ul>
                            </TooltipContent>
                          </UiTooltip>
                        ) : (
                          <span className="font-medium">{r.label}</span>
                        )}
                        {r.subLabel && (
                          <span className="text-xs text-muted-foreground">· {r.subLabel}</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2 pl-4 text-right font-mono whitespace-nowrap">
                      <span className="mr-2 text-xs text-muted-foreground">{fmtMoneyCompact(r.currentValue)}</span>
                      <span>{r.moneyAllocation.toFixed(1)}%</span>
                    </td>
                    <td className="py-2 pl-4 text-right font-mono text-muted-foreground whitespace-nowrap">
                      <span className="mr-2 text-xs">{fmtMoneyCompact(r.totalCost)}</span>
                      <span className="text-foreground">{r.costWeight.toFixed(2)}%</span>
                    </td>
                    <td className={cn("py-2 pl-4 text-right font-mono whitespace-nowrap", toneOf(r.returnPercent))}>
                      {fmtPercent(r.returnPercent, 2)}
                    </td>
                    <td className={cn("py-2 pl-4 text-right font-mono font-semibold whitespace-nowrap", toneOf(r.returnContribution))}>
                      {fmtPercent(r.returnContribution, 2)}
                    </td>
                    <td className="py-2 pl-4 text-right font-mono whitespace-nowrap">
                      {r.shareOfReturn.toFixed(2)}%
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t-2 border-border font-semibold">
                  <td className="pt-2.5 pr-4">{t("home.attrTotalRow")}</td>
                  <td className="pt-2.5 pl-4 text-right font-mono whitespace-nowrap">
                    <span className="mr-2 text-xs font-normal text-muted-foreground">{fmtMoneyCompact(attribution.totalValue)}</span>
                    100.0%
                  </td>
                  <td className="pt-2.5 pl-4 text-right font-mono whitespace-nowrap">
                    <span className="mr-2 text-xs font-normal text-muted-foreground">{fmtMoneyCompact(attribution.totalCost)}</span>
                    100.00%
                  </td>
                  <td className="pt-2.5 pl-4 text-right text-muted-foreground">—</td>
                  <td className={cn("pt-2.5 pl-4 text-right font-mono whitespace-nowrap", toneOf(attribution.totalReturnPercent))}>
                    {fmtPercent(attribution.totalReturnPercent, 2)}
                  </td>
                  <td className="pt-2.5 pl-4 text-right font-mono whitespace-nowrap">100.00%</td>
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}
    </ChartCard>
  );
};
