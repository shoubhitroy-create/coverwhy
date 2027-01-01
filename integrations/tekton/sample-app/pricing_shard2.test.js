"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { tierDiscount } = require("./pricing.js");

test("tierDiscount gold", () => {
  assert.equal(tierDiscount(1000, "gold"), 150);
});

test("tierDiscount silver and default", () => {
  assert.equal(tierDiscount(1000, "silver"), 50);
  assert.equal(tierDiscount(1000, "none"), 0);
});
