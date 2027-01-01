package ledger

import "testing"

func TestLedgerCredit(t *testing.T) {
	if got := ClassifyEntry(10); got != "credit" {
		t.Fatalf("got %q, want credit", got)
	}
}
