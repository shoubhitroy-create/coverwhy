package ledger

import "testing"

func TestLedgerCredit(t *testing.T) {
	if got := ClassifyEntry(10); got != "credit" {
		t.Fatalf("got %q, want credit", got)
	}
}

func TestLedgerDebit(t *testing.T) {
	if got := ClassifyEntry(-5); got != "debit" {
		t.Fatalf("got %q, want debit", got)
	}
}

func TestLedgerFlat(t *testing.T) {
	if got := ClassifyEntry(0); got != "flat" {
		t.Fatalf("got %q, want flat", got)
	}
}
