import assert from "node:assert/strict";
import { selectFilingPair, filingPeriodOrder } from "./thesisFilingEvidence.ts";

const record = (fy: string, quarter: number, netProfit: number) => ({
  fy,
  quarter,
  quarter_label: `Q${quarter} FY ${fy}`,
  raw: { "Net Profit": netProfit },
  computed: {},
  pdf_filename: `${fy}-q${quarter}.pdf`,
  parsed_at: "2026-01-01",
});

{
  const pair = selectFilingPair([record("2081-82", 2, 70), record("2082-83", 2, 90), record("2082-83", 3, 110)] as never[]);
  assert.equal(pair?.current.fy, "2082-83");
  assert.equal(pair?.current.quarter, 3);
  assert.equal(pair?.prior, null);
  const withExactPrior = selectFilingPair([record("2081-82", 3, 80), record("2082-83", 3, 110)] as never[]);
  assert.equal(withExactPrior?.priorValue, 80);
  assert.equal(withExactPrior?.currentValue, 110);
}

{
  const pair = selectFilingPair([record("2080-81", 1, 30), record("2082-83", 1, 50)] as never[]);
  assert.equal(pair?.prior, null);
  assert.equal(pair?.priorValue, null);
}

{
  assert.ok(filingPeriodOrder("2082-83", 2) > filingPeriodOrder("2082-83", 1));
  assert.ok(filingPeriodOrder("2083-84", 1) > filingPeriodOrder("2082-83", 4));
}

console.log("Filing comparison checks passed (exact prior FY, missing prior, period ordering).");
