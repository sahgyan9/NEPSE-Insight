import type { RefObject } from "react";
import * as PopoverPrimitive from "@radix-ui/react-popover";
import { Popover, PopoverContent } from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import { Keys } from "@/components/Kbd";
import { useT } from "@/i18n";
import { EVENT_TOGGLE_JUMP_LINKS } from "@/lib/shortcuts";

/** Where the popup points: the keyboard icon, the "More" menu that holds it on narrower screens, or the phone menu */
export type JumpHintPlace = "keyboard" | "more" | "menu";

/** Added to the button the popup points at, so it is clear which one is meant */
export const HINT_TARGET_CLASS = "bg-primary/15 text-primary ring-2 ring-primary/60 ring-offset-2 ring-offset-card";

interface JumpHiddenHintProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Header button the popup points at */
  anchorRef: RefObject<HTMLElement>;
  place: JumpHintPlace;
}

/** Popup shown after "Jump to" is hidden. Closes on outside click and Esc. */
export const JumpHiddenHint = ({ open, onOpenChange, anchorRef, place }: JumpHiddenHintProps) => {
  const { t } = useT();
  const onPhone = place === "menu";
  const bodyKey = { keyboard: "nav.jumpHintBody", more: "nav.jumpHintBodyMore", menu: "nav.jumpInMenu" }[place];
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverPrimitive.Anchor virtualRef={anchorRef} />
      {/* Not role="dialog": ShortcutsProvider ignores keys while a dialog is open, and j must work here. */}
      <PopoverContent
        role="group"
        aria-labelledby="jump-hint-title"
        aria-describedby="jump-hint-body"
        sideOffset={6}
        collisionPadding={12}
        className="space-y-2 border-primary/50 text-sm"
      >
        <p id="jump-hint-title" className="font-semibold">
          {t(onPhone ? "nav.jumpHidden" : "nav.jumpHintTitle")}
        </p>
        <p id="jump-hint-body" className="text-muted-foreground">
          {t(bodyKey)}
        </p>
        <Button
          variant="outline"
          size="sm"
          className="h-11 gap-2 lg:h-8"
          onClick={() => window.dispatchEvent(new CustomEvent(EVENT_TOGGLE_JUMP_LINKS))}
        >
          {t("nav.jumpShowAgain")}
          {!onPhone && <Keys keys={["j"]} />}
        </Button>
        <PopoverPrimitive.Arrow width={14} height={7} className="fill-primary/50" />
      </PopoverContent>
    </Popover>
  );
};
