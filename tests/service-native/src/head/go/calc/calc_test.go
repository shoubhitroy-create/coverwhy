package calc

import "testing"

func TestClampInside(t *testing.T) {
	if Clamp(5, 1, 9) != 5 {
		t.Fatal("inside")
	}
}

func TestClampLow(t *testing.T) {
	if Clamp(0, 1, 9) != 1 {
		t.Fatal("low")
	}
}

func TestSign(t *testing.T) {
	if Sign(-3) != -1 || Sign(0) != 0 {
		t.Fatal("sign")
	}
}

func TestStep(t *testing.T) {
	if Step(1) != 2 {
		t.Fatal("step")
	}
}

func TestSum(t *testing.T) {
	if Sum([]int{1, 2}, false) != 3 {
		t.Fatal("sum")
	}
}
