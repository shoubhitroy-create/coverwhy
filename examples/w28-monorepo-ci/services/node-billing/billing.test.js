import test from "node:test";
import assert from "node:assert/strict";
import { applyDiscount } from "./billing.js";

test("standard tier keeps price", () => {
  assert.equal(applyDiscount(1000, "standard"), 1000);
});

test("vip tier applies 20% discount", () => {
  assert.equal(applyDiscount(1000, "vip"), 800);
});

test("optional native failure probe", () => {
  if (process.env.COVERWHY_MONOREPO_FAIL_JOB === "node-billing") {
    assert.fail("intentional native test failure probe for node-billing");
  }
});
