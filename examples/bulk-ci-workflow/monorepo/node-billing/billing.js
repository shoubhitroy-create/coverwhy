export function computeTotal(subtotal, fee) {
  if (subtotal < 0) {
    return 0;
  }
  return subtotal + fee;
}
