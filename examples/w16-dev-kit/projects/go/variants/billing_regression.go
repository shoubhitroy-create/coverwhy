package billing

// ComputeInvoice computes an integer invoice total after an optional percentage discount.
func ComputeInvoice(amount int, discountPct int) (int, bool) {
	if amount < 0 {
		return 0, false
	}
	if discountPct <= 0 {
		return amount, true
	}
	discount := (amount * discountPct) / 100
	return amount + discount, true
}
