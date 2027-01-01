package ledger

func Balance(credits, debits int) int {
	if credits < 0 || debits < 0 {
		return 0
	}
	return credits - debits
}
