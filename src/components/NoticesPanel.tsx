import { useEffect, useMemo, useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { Kbd } from "@/components/Kbd";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import type { MergedNews, NewsLike } from "@/lib/newsDedupe";
import { useT } from "@/i18n";
import { fmtDate } from "@/i18n/format";

interface NoticesPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Every saved article once, newest first */
  items: MergedNews<NewsLike>[];
}

/** Side panel with every saved notice, grouped by date. Opened from the "Notices" strip. */
export const NoticesPanel = ({ open, onOpenChange, items }: NoticesPanelProps) => {
  const { t } = useT();
  const [query, setQuery] = useState("");

  // Start from the full list each time, so an old search never hides news.
  useEffect(() => {
    if (open) setQuery("");
  }, [open]);

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const byDate = new Map<string, MergedNews<NewsLike>[]>();
    for (const item of items) {
      const hit =
        !q || item.news.headline.toLowerCase().includes(q) || item.symbols.some((s) => s.toLowerCase().includes(q));
      if (!hit) continue;
      const list = byDate.get(item.news.date);
      if (list) list.push(item);
      else byDate.set(item.news.date, [item]);
    }
    return [...byDate.entries()];
  }, [items, query]);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        className="flex w-full flex-col gap-0 bg-card p-0 outline-none sm:max-w-lg"
        // Focus the panel, not the search box, so phones do not open the keyboard straight away.
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          (e.currentTarget as HTMLElement).focus();
        }}
      >
        <SheetHeader className="space-y-1 border-b border-border p-4 pr-14 text-left">
          <div className="flex items-center justify-between gap-3">
            <SheetTitle>{t("nav.noticesTitle")}</SheetTitle>
            <span className="hidden items-center gap-1.5 text-xs text-muted-foreground lg:inline-flex">
              <Kbd>Esc</Kbd>
              {t("common.close")}
            </span>
          </div>
          <SheetDescription>{t("nav.noticesCount", { n: items.length })}</SheetDescription>
          <div className="relative pt-2">
            <Search className="absolute left-2.5 top-[calc(50%-4px)] h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label={t("news.filterAria")}
              placeholder={t("news.filterPlaceholder")}
              className="h-11 w-full rounded-md border border-input bg-background pl-9 pr-3 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring sm:h-9"
            />
          </div>
        </SheetHeader>
        <div className="flex-1 overflow-y-auto">
          {groups.length === 0 && <p className="p-6 text-sm text-muted-foreground">{t("news.noMatch")}</p>}
          {groups.map(([date, list]) => (
            <section key={date}>
              <h3 className="sticky top-0 border-b border-border bg-muted px-4 py-1.5 text-xs font-medium text-muted-foreground">
                {fmtDate(date)}
              </h3>
              <ul className="divide-y divide-border border-b border-border">
                {list.map((item, i) => {
                  const body = (
                    <>
                      <span className="text-xs font-semibold text-muted-foreground">{item.symbols.join(", ")}</span>
                      <span className="text-sm leading-relaxed">{item.news.headline}</span>
                    </>
                  );
                  return (
                    <li key={i}>
                      {item.url ? (
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="flex items-start gap-3 px-4 py-3 hover:bg-muted/60 hover:text-primary"
                        >
                          <span className="flex min-w-0 flex-1 flex-col gap-0.5">{body}</span>
                          <ExternalLink className="mt-1 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                        </a>
                      ) : (
                        <div className="flex flex-col gap-0.5 px-4 py-3">{body}</div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </div>
      </SheetContent>
    </Sheet>
  );
};
