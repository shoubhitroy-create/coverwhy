package calc

import "testing"

func TestCalc(t *testing.T) {
	if (&Acc{}).Add(2) != 2 || Sign(-1) != -1 {
		t.Fatal()
	}
}
