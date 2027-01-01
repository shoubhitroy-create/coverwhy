package goledger

import (
	"os"
	"testing"
)

func TestBalanceDeltaApply(t *testing.T) {
	got, ok := BalanceDelta(100, -25)
	if !ok || got != 75 {
		t.Fatalf("BalanceDelta(100, -25) = (%d, %v), want (75, true)", got, ok)
	}
}

func TestBalanceDeltaZero(t *testing.T) {
	got, ok := BalanceDelta(50, 0)
	if !ok || got != 50 {
		t.Fatalf("BalanceDelta(50, 0) = (%d, %v), want (50, true)", got, ok)
	}
}

func TestOptionalNativeFailureProbe(t *testing.T) {
	if os.Getenv("COVERWHY_MONOREPO_FAIL_JOB") == "go-ledger" {
		t.Fatal("intentional native test failure probe for go-ledger")
	}
}
