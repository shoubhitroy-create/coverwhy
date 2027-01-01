package demo

import "testing"

func TestUsed(t *testing.T) {
	Empty()
	if Used() != 1 {
		t.Fail()
	}
}
