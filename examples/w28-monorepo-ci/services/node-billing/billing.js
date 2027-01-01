export function applyDiscount(cents, tier) {
  if (cents < 0) {
    throw new RangeError("cents must be nonnegative");
  }
  if (tier === "vip") {
    return Math.round(cents * 0.8);
  }
  if (tier === "partner") {
    return Math.round(cents * 0.9);
  }
  return cents;
}
