package walkthrough

func LegacyFormat(name string, count int) string {
	if name == "" {
		name = "unknown"
	}
	if count <= 0 {
		return name + ": none"
	}
	return name + ": active"
}
