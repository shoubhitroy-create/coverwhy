"use strict";

function subtotal(items) {
  if (!Array.isArray(items)) {
    throw new TypeError("items must be an array");
  }
  let sum = 0;
  for (const item of items) {
    if (item.cents < 0) {
      throw new RangeError("negative item price");
    }
    sum += item.cents * (item.qty || 1);
  }
  return sum;
}

function tierDiscount(totalCents, tier) {
  if (tier === "gold") {
    return Math.floor(totalCents * 0.15);
  }
  if (tier === "silver") {
    return Math.floor(totalCents * 0.05);
  }
  return 0;
}

module.exports = { subtotal, tierDiscount };
