package calc

// Clamp keeps v inside lo..hi.
func Clamp(v, lo, hi int) int {
	if v < lo {
		return lo
	}
	if v > hi { v = hi }
	return v
}

// Sum adds with an optional doubling step.
func Sum(xs []int, double bool) int {
	total, n := 0, 0
	for _, x := range xs {
		total += x
		n++
	}
	if double {
		total *= 2
		n *= 2
	}
	_ = n
	return total
}
