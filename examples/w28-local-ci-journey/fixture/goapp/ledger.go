package goapp

func ApplyFee(cents int) int {
	if cents >= 1000 {
		return cents - 50
	}
	return cents
}
