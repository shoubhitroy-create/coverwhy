package types

import "testing"

func TestItem(t *testing.T) {
	if (Item{Count: 1}).Count != 1 {
		t.Fatal("count")
	}
}
