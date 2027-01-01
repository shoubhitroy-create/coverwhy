package billing

import "testing"

func TestApplyCapBelowLimit(t *testing.T) {
	got, ok := ApplyCap(50, 100)
	if !ok || got != 50 {
		t.Fatalf("got (%d, %v), want (50, true)", got, ok)
	}
}
