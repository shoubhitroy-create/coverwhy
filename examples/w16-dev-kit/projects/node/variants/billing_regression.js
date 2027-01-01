export function computeInvoice(amount, discountPct = 0) {
  if (amount < 0) {
    throw new RangeError("amount must be non-negative");
  }
  if (discountPct <= 0) {
    return amount;
  }
  const discount = Math.floor((amount * discountPct) / 100);
  return amount + discount;
}
