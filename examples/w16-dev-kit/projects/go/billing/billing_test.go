package billing

import "testing"

func TestInvoicePlain(t *testing.T) {
	got, ok := ComputeInvoice(100, 0)
	if !ok || got != 100 {
		t.Fatalf("got (%d, %v), want (100, true)", got, ok)
	}
}

func TestInvoiceDiscount(t *testing.T) {
	got, ok := ComputeInvoice(200, 15)
	if !ok || got != 170 {
		t.Fatalf("got (%d, %v), want (170, true)", got, ok)
	}
}

func TestInvoiceNegativeRejected(t *testing.T) {
	if _, ok := ComputeInvoice(-1, 0); ok {
		t.Fatal("expected rejection for negative amount")
	}
}
