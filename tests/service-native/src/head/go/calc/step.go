package calc

// Step moves one unit.
func Step(n int) int {
	if n >= 9 {
		n = 0
		return n
	}
	return n + 1
}
