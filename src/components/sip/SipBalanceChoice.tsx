import { useId } from "react";
import { useT } from "@/i18n";
import { fmtUnits } from "@/components/sip/sipFormat";

interface Props {
  /** Units in the holding now */
  held: number;
  /** Units the entries would add */
  added: number;
  /** true: the units are new; false: the balance already has them; null: not chosen */
  value: boolean | null;
  onChange: (value: boolean) => void;
}

/** Whether the units being added are already in the Meroshare balance, with the result of each answer. */
export const SipBalanceChoice = ({ held, added, value, onChange }: Props) => {
  const { t } = useT();
  const id = useId();
  return (
    <div role="radiogroup" aria-labelledby={`${id}-label`} className="space-y-1 border-t border-border pt-4 text-sm">
      <p id={`${id}-label`} className="font-medium">
        {t("sip.balanceAsk", { units: fmtUnits(held) })}
      </p>
      {[false, true].map((isNew) => (
        <label key={String(isNew)} className="flex min-h-10 cursor-pointer items-center gap-2.5 leading-snug">
          <input
            type="radio"
            name={`${id}-balance`}
            className="h-4 w-4 shrink-0 accent-primary"
            checked={value === isNew}
            onChange={() => onChange(isNew)}
          />
          {isNew ? t("sip.balanceNo", { units: fmtUnits(held + added) }) : t("sip.balanceYes", { units: fmtUnits(held) })}
        </label>
      ))}
    </div>
  );
};
