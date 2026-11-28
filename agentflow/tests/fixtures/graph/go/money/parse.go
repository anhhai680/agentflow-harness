package money

import "strconv"

// Parse reads an amount in cents.
func Parse(text string) (Amount, error) {
	cents, err := strconv.ParseInt(text, 10, 64)
	return Amount{cents: cents}, err
}
