package calc

type Acc struct{ n int }

func (a *Acc) Add(x int) int {
	if x < 0 {
		return 0
	}
	a.n += x
	return a.n
}

func Sign(x int) int {
	f := func() int { return -1 }
	if x < 0 {
		return f()
	}
	return 1
}

func Unused() {}
