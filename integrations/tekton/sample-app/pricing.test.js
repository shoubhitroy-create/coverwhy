"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { subtotal } = require("./pricing.js");

test("subtotal computes sum", () => {
  assert.equal(subtotal([{ cents: 500, qty: 2 }, { cents: 300 }]), 1300);
});

test("subtotal rejects invalid input", () => {
  assert.throws(() => subtotal("bad"), TypeError);
  assert.throws(() => subtotal([{ cents: -1 }]), RangeError);
});

test("optional controls", (t) => {
  if (process.env.CW_SAMPLE_SKIP === "1") {
    t.skip("controlled skip for CoverWhy CI test");
    return;
  }
  if (process.env.CW_SAMPLE_FAIL_NATIVE === "1") {
    assert.fail("controlled native test failure");
  }
  assert.equal(subtotal([]), 0);
});
