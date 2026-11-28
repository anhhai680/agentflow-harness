package checks

// Require panics when ok is false.
func Require(ok bool) {
	if !ok {
		panic("required")
	}
}
