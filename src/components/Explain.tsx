import { Info } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { getGlossaryEntry, type GlossaryKey } from "@/lib/glossary";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { MetricBenchmark } from "@/types/quarterly";

interface ExplainProps {
  /** Key into the glossary, or pass custom text */
  term?: GlossaryKey;
  text?: string;
  title?: string;
  /** Custom example, shown on its own line. Glossary terms bring their own. */
  example?: string;
  className?: string;
  /** Plain-language interpretation of this stock's current value */
  dynamicReading?: string;
  /** Sector benchmark statistics for this metric */
  benchmark?: MetricBenchmark | null;
  /** Display name of the active sector */
  sectorLabel?: string;
  /** Plain-language expectation across the industry */
  expectation?: string;
  /** Formatter for benchmark numbers */
  formatBenchmarkValue?: (v: number) => string;
}

const defaultFmtBenchmark = (v: number): string =>
  v.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Small info icon that opens a plain-language definition on tap. */
export const Explain = ({
  term,
  text,
  title,
  example,
  className,
  dynamicReading,
  benchmark,
  sectorLabel,
  expectation,
  formatBenchmarkValue,
}: ExplainProps) => {
  const { t } = useT();
  const entry = term ? getGlossaryEntry(term) : undefined;
  const body = text ?? entry?.text;
  const heading = title ?? entry?.title;
  const sample = example ?? (text ? undefined : entry?.example);
  const hasBenchmark =
    !!benchmark &&
    benchmark.count > 0 &&
    (benchmark.median != null || benchmark.best != null || (benchmark.p25 != null && benchmark.p75 != null));
  const hasDynamic = !!dynamicReading || hasBenchmark || !!expectation;

  if (!body && !hasDynamic) return null;

  const fmtVal = formatBenchmarkValue ?? defaultFmtBenchmark;

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={heading ? t("glossary.ui_whatIs", { term: heading }) : t("glossary.ui_whatIsThis")}
          className={cn(
            // The visible icon stays small; the padding gives a larger tap area without shifting text.
            "relative inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full align-middle text-muted-foreground before:absolute before:-inset-3 before:content-[''] hover:text-foreground",
            className
          )}
        >
          <Info className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        className={cn(
          hasDynamic ? "w-[min(22rem,calc(100vw-2rem))]" : "w-[min(20rem,calc(100vw-2rem))]",
          "text-sm"
        )}
        align="start"
        collisionPadding={16}
      >
        {heading && <p className="mb-1 font-semibold leading-relaxed text-foreground">{heading}</p>}

        {hasDynamic ? (
          <div className="space-y-2.5">
            <div>
              {body && <p className="leading-relaxed text-muted-foreground">{body}</p>}
              {dynamicReading && (
                <p className="mt-1.5 rounded-md border border-border bg-muted/50 px-2.5 py-1.5 text-xs font-medium leading-relaxed text-foreground">
                  {dynamicReading}
                </p>
              )}
            </div>

            {hasBenchmark && benchmark && (
              <div className="border-t border-border pt-2">
                <p className="text-xs font-semibold text-foreground">
                  {sectorLabel
                    ? t("quarterly.explainIndustryTitle", { sector: sectorLabel })
                    : t("quarterly.explainIndustryFallback")}
                  <span className="ml-1 font-normal text-muted-foreground">
                    ({t("quarterly.explainPeerCount", { n: benchmark.count })})
                  </span>
                </p>
                <dl className="mt-1.5 space-y-1 text-xs">
                  {benchmark.median != null && (
                    <div className="flex items-baseline justify-between gap-2">
                      <dt className="text-muted-foreground">{t("quarterly.colSectorMedian")}</dt>
                      <dd className="font-mono tabular-nums font-semibold text-foreground">
                        {fmtVal(benchmark.median)}
                      </dd>
                    </div>
                  )}
                  {benchmark.p25 != null && benchmark.p75 != null && (
                    <div className="flex items-baseline justify-between gap-2">
                      <dt className="text-muted-foreground">{t("quarterly.explainTypicalRange")}</dt>
                      <dd className="font-mono tabular-nums text-foreground">
                        {fmtVal(benchmark.p25)} – {fmtVal(benchmark.p75)}
                      </dd>
                    </div>
                  )}
                  {benchmark.best != null && (
                    <div className="flex items-baseline justify-between gap-2">
                      <dt className="text-muted-foreground">{t("quarterly.explainSectorTop")}</dt>
                      <dd className="font-mono tabular-nums font-semibold text-primary">
                        {benchmark.best.symbol} ({fmtVal(benchmark.best.value)})
                      </dd>
                    </div>
                  )}
                </dl>
              </div>
            )}

            {expectation && (
              <div className="border-t border-border pt-2">
                <p className="text-xs font-semibold text-foreground">{t("quarterly.explainExpectedTitle")}</p>
                <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{expectation}</p>
              </div>
            )}
          </div>
        ) : (
          <>
            {body && <p className="leading-relaxed text-muted-foreground">{body}</p>}
            {sample && (
              <div className="mt-2 border-t border-border pt-2">
                <p className="text-xs font-semibold text-foreground">{t("glossary.ui_example")}</p>
                <p className="mt-0.5 leading-relaxed text-foreground">{sample}</p>
              </div>
            )}
          </>
        )}
      </PopoverContent>
    </Popover>
  );
};
