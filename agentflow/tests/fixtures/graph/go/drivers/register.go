package drivers

var registered = map[string]bool{}

func init() {
	registered["memory"] = true
}
