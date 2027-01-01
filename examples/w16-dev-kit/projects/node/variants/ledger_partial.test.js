import assert from "node:assert/strict";
import test from "node:test";

import { classifyEntry } from "./ledger.js";

test("ledger credit", () => {
  assert.equal(classifyEntry(10), "credit");
});
