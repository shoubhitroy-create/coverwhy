package ledger

import "testing"

func TestBalancePositive(t *testing.T) {
	if got := Balance(100, 35); got != 65 {
		t.Fatalf("got %d want 65", got)
	}
}
