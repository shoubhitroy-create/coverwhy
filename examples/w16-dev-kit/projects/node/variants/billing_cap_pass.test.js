import assert from "node:assert/strict";
import test from "node:test";

import { applyCap } from "./billing.js";

test("applyCap below limit", () => {
  assert.equal(applyCap(50, 100), 50);
});

test("applyCap above limit", () => {
  assert.equal(applyCap(150, 100), 100);
});

test("applyCap negative rejected", () => {
  assert.throws(() => applyCap(10, -5), RangeError);
});
