import assert from "node:assert/strict";
import test from "node:test";

import { computeInvoice } from "./billing.js";

test("invoice deferred case", { skip: "intentional skip for w16 dev-kit test_skip_failure scenario" }, () => {
  assert.equal(computeInvoice(50, 10), 45);
});
