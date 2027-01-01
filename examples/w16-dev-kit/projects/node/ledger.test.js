import assert from "node:assert/strict";
import test from "node:test";

import { classifyEntry } from "./ledger.js";

test("ledger credit", () => {
  assert.equal(classifyEntry(10), "credit");
});

test("ledger debit", () => {
  assert.equal(classifyEntry(-5), "debit");
});

test("ledger flat", () => {
  assert.equal(classifyEntry(0), "flat");
});
