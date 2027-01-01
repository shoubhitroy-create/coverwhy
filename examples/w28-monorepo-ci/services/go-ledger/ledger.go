package goledger

// BalanceDelta computes a bounded signed ledger update.
func BalanceDelta(current, delta int) (int, bool) {
	if delta == 0 {
		return current, true
	}
	next := current + delta
	if next < 0 {
		return current, false
	}
	return next, true
}
