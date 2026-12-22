import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { X } from "lucide-react";
import { Keys } from "@/components/Kbd";
import { jumpToSection } from "@/lib/jumpTo";
import { EVENT_JUMP_LINKS_CHANGED, EVENT_TOGGLE_JUMP_LINKS, findShortcut } from "@/lib/shortcuts";
import { useT } from "@/i18n";

const LINKS: { labelKey: string; route: string; section?: string }[] = [
  { labelKey: "nav.holdings", route: "/", section: "holdings" },
  { labelKey: "nav.scSectorAllocation", route: "/", section: "sector-allocation" },
  { labelKey: "nav.watchlist", route: "/", section: "watchlist" },
  { labelKey: "nav.news", route: "/", section: "news" },
  { labelKey: "nav.dividends", route: "/dividends" },
  { labelKey: "nav.risk", route: "/risk" },
  { labelKey: "nav.research", route: "/research" },
];

const STORAGE_KEY = "pi_jump_links_hidden";

const readHidden = (): boolean => {
  try {
    return localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
};

/**
 * Plain "Jump to" links for mouse and touch users; key caps show on wide screens only.
 * Can be hidden with the close button or the j shortcut, and the choice is remembered. The header
 * listens for the change and shows a popup at the keyboard icon saying how to get the links back.
 */
export const JumpLinks = () => {
  const { t } = useT();
  const navigate = useNavigate();
  const [hidden, setHidden] = useState(readHidden);

  const changeHidden = useCallback((next: boolean) => {
    setHidden(next);
    try {
      localStorage.setItem(STORAGE_KEY, next ? "1" : "0");
    } catch {
      /* storage unavailable: applies to this visit only */
    }
    window.dispatchEvent(new CustomEvent(EVENT_JUMP_LINKS_CHANGED, { detail: { hidden: next } }));
  }, []);

  useEffect(() => {
    const toggle = () => changeHidden(!hidden);
    window.addEventListener(EVENT_TOGGLE_JUMP_LINKS, toggle);
    return () => window.removeEventListener(EVENT_TOGGLE_JUMP_LINKS, toggle);
  }, [hidden, changeHidden]);

  if (hidden) return null;

  return (
    <nav aria-label={t("nav.jumpTo")} className="flex items-start justify-between gap-3 text-sm lg:items-center">
      <div className="flex min-w-0 flex-wrap items-center gap-x-5 gap-y-1.5">
        <span className="text-muted-foreground">{t("nav.jumpTo")}</span>
        {LINKS.map((l) => {
          const sc = findShortcut(l.route, l.section);
          const href = l.route + (l.section ? `#${l.section}` : "");
          return (
            <Link
              key={l.labelKey}
              to={href}
              onClick={(e) => {
                // Already on this page: the hash may not change, so scroll directly.
                if (l.route === window.location.pathname && l.section) {
                  e.preventDefault();
                  navigate(href, { replace: true });
                  jumpToSection(l.section);
                }
              }}
              className="inline-flex min-h-[44px] items-center gap-1.5 font-medium lg:min-h-0 text-primary hover:underline"
            >
              {t(l.labelKey)}
              {sc && <Keys keys={sc.keys} className="hidden lg:inline-flex" />}
            </Link>
          );
        })}
      </div>
      <button
        type="button"
        onClick={() => changeHidden(true)}
        aria-label={t("nav.jumpHide")}
        title={`${t("nav.jumpHide")} (j)`}
        className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground lg:h-7 lg:w-7"
      >
        <X className="h-4 w-4" aria-hidden="true" />
      </button>
    </nav>
  );
};
