import { History } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

interface BackfilledRatioBadgeProps {
  note?: string | null;
}

/**
 * Compact indicator shown beside P/B or P/E when the value is backfilled
 * from a historical/quarterly snapshot rather than computed from live LTP.
 */
export const BackfilledRatioBadge = ({ note }: BackfilledRatioBadgeProps) => (
  <TooltipProvider>
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge
          variant="outline"
          className="h-4 gap-0.5 border-amber-500/40 bg-amber-500/10 px-1 text-[10px] font-medium text-amber-600 dark:text-amber-400 cursor-help shrink-0"
        >
          <History className="h-2.5 w-2.5" />
          Hist
        </Badge>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-[260px]">
        <p className="font-medium text-xs">Backfilled / Snapshot Ratio</p>
        <p className="text-xs text-muted-foreground mt-1">
          {note || "Not computed from live LTP — using a stored or quarterly snapshot."}
        </p>
      </TooltipContent>
    </Tooltip>
  </TooltipProvider>
);
