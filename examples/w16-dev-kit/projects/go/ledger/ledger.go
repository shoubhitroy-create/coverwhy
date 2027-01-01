package ledger

// ClassifyEntry classifies a signed ledger delta as credit, debit, or flat.
func ClassifyEntry(delta int) string {
	if delta > 0 {
		return "credit"
	}
	if delta < 0 {
		return "debit"
	}
	return "flat"
}
