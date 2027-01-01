import assert from "node:assert/strict";
import test from "node:test";

import { applyCap } from "./billing.js";

test("applyCap below limit", () => {
  assert.equal(applyCap(50, 100), 50);
});
