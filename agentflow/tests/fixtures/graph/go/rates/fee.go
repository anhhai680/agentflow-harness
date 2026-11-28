package rates

import "example.com/acme/money"

// Fee is the fee charged on an amount.
func Fee(amount money.Amount) money.Amount {
	return amount
}
