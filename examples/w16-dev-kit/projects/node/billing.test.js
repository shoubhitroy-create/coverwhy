import assert from "node:assert/strict";
import test from "node:test";

import { computeInvoice } from "./billing.js";

test("invoice plain", () => {
  assert.equal(computeInvoice(100), 100);
});

test("invoice discount", () => {
  assert.equal(computeInvoice(200, 15), 170);
});

test("invoice negative rejected", () => {
  assert.throws(() => computeInvoice(-1), RangeError);
});
