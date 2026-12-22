import { useState } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useToast } from "@/hooks/use-toast";
import { fmtDate } from "@/i18n/format";
import { useT } from "@/i18n";
import { removeSipEntries, type SipRow } from "@/services/sipApi";

/** Remove button with a short confirmation, for entries typed in on this page. */
export const SipRemoveEntry = ({ row, onChanged }: { row: SipRow; onChanged: () => void }) => {
  const { t } = useT();
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const question = t("sip.removeAsk", { date: fmtDate(row.date) });

  const remove = async () => {
    if (!row.id) return;
    setBusy(true);
    try {
      await removeSipEntries([row.id]);
      setOpen(false);
      onChanged();
    } catch (e) {
      toast({ title: t("sip.removeErr", { reason: (e as Error).message }), variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="h-10 w-10 text-muted-foreground md:h-8 md:w-8"
          aria-label={question}
        >
          <Trash2 className="h-4 w-4" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64 space-y-3 text-left text-sm">
        <div>
          <p className="font-medium">{question}</p>
          {!!row.heldUnits && (
            <p className="text-muted-foreground">
              {t("sip.removeHeld", { units: row.heldUnits.toLocaleString("en-IN", { maximumFractionDigits: 2 }) })}
            </p>
          )}
        </div>
        <Button variant="destructive" size="sm" className="h-10 w-full" onClick={remove} disabled={busy}>
          {t("common.remove")}
        </Button>
      </PopoverContent>
    </Popover>
  );
};
