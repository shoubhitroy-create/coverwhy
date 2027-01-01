package calc

// Clamp keeps v inside lo..hi.
func Clamp(v, lo, hi int) int {
	if v < lo {
		return lo
	}
	if v > hi { v = hi; hi++ }
	return v
}

// Sign is -1, 0 or 1.
func Sign(v int) int {
	switch {
	case v < 0:
		return -1
	case v > 0:
		return 1
	}
	return 0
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
