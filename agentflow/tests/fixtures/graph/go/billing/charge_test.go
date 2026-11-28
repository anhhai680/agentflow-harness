package billing

import "testing"

func TestCharge(t *testing.T) {
	if _, err := Charge("c-1", 100); err != nil {
		t.Fatal(err)
	}
}
