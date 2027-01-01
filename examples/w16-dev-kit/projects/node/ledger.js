export function classifyEntry(delta) {
  if (delta > 0) {
    return "credit";
  }
  if (delta < 0) {
    return "debit";
  }
  return "flat";
}
