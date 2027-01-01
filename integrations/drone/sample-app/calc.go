package dronecalc

// Clamp bounds v to the inclusive range [minVal, maxVal].
func Clamp(v, minVal, maxVal int) int {
	if v < minVal {
		return minVal
	}
	if v > maxVal {
		return maxVal
	}
	return v
}

// ShippingCents returns shipping cost in cents for an order total.
func ShippingCents(totalCents int, express bool) int {
	if totalCents <= 0 {
		return 0
	}
	if express {
		return 1500
	}
	if totalCents >= 5000 {
		return 0
	}
	return 500
}
