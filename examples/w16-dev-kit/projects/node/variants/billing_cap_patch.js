export function computeInvoice(amount, discountPct = 0) {
  if (amount < 0) {
    throw new RangeError("amount must be non-negative");
  }
  if (discountPct <= 0) {
    return amount;
  }
  const discount = Math.floor((amount * discountPct) / 100);
  return amount - discount;
}

export function applyCap(total, cap) {
  if (cap < 0) {
    throw new RangeError("cap must be non-negative");
  }
  if (total > cap) {
    return cap;
  }
  return total;
}
