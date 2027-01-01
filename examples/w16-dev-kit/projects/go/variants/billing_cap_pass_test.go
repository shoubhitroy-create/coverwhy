package billing

import "testing"

func TestApplyCapBelowLimit(t *testing.T) {
	got, ok := ApplyCap(50, 100)
	if !ok || got != 50 {
		t.Fatalf("got (%d, %v), want (50, true)", got, ok)
	}
}

func TestApplyCapAboveLimit(t *testing.T) {
	got, ok := ApplyCap(150, 100)
	if !ok || got != 100 {
		t.Fatalf("got (%d, %v), want (100, true)", got, ok)
	}
}

func TestApplyCapNegativeRejected(t *testing.T) {
	if _, ok := ApplyCap(10, -5); ok {
		t.Fatal("expected rejection for negative cap")
	}
}
