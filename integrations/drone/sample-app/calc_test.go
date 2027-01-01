package dronecalc

import (
	"os"
	"testing"
)

func TestClamp(t *testing.T) {
	if got := Clamp(5, 0, 10); got != 5 {
		t.Fatalf("expected 5, got %d", got)
	}
	if got := Clamp(-2, 0, 10); got != 0 {
		t.Fatalf("expected 0, got %d", got)
	}
	if got := Clamp(20, 0, 10); got != 10 {
		t.Fatalf("expected 10, got %d", got)
	}
}

func TestShippingCents(t *testing.T) {
	if got := ShippingCents(0, false); got != 0 {
		t.Fatalf("expected 0, got %d", got)
	}
	if got := ShippingCents(1000, true); got != 1500 {
		t.Fatalf("expected 1500, got %d", got)
	}
	if got := ShippingCents(6000, false); got != 0 {
		t.Fatalf("expected 0, got %d", got)
	}
	if got := ShippingCents(1000, false); got != 500 {
		t.Fatalf("expected 500, got %d", got)
	}
}

func TestOptionalControls(t *testing.T) {
	if os.Getenv("CW_SAMPLE_SKIP") == "1" {
		t.Skip("controlled skip for CoverWhy CI test")
	}
	if os.Getenv("CW_SAMPLE_FAIL_NATIVE") == "1" {
		t.Fatal("controlled native test failure")
	}
}
