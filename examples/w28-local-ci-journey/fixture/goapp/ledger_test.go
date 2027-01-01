package goapp

import "testing"

func TestApplyFeeHigh(t *testing.T) {
	if got := ApplyFee(1200); got != 1150 {
		t.Fatalf("got %d, want 1150", got)
	}
}
