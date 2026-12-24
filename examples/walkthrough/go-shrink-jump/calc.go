package walkthrough

func Add(a, b int) int {
	return a + b
}

func ClampPositive(n int) int {
	if n < 0 {
		return 0
	}
	return n
}
