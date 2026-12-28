import { expect, test } from "vitest";

import { evidenceBanner } from "./query-presentation";

test("does not present candidate count as confidence when backend confidence is none", () => {
  expect(evidenceBanner("none", 12)).toBeNull();
});

test("uses cautious wording for low-confidence evidence", () => {
  expect(evidenceBanner("low", 4)).toEqual({
    className: "border-[#edd9bd] bg-[#fdf7ef] text-[#9a5b13]",
    label: "检索到 4 条相关性较弱的证据，请结合原文核验",
  });
});

test("shows high confidence only when the backend reports high", () => {
  expect(evidenceBanner("high", 2)).toEqual({
    className: "border-[#c6e3dc] bg-[#edf7f4] text-[#14554d]",
    label: "检索到 2 条高相关证据",
  });
});
