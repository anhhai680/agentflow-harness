package billing

import (
	"fmt"

	"example.com/acme/money"
	r "example.com/acme/rates"
	"github.com/google/uuid"

	. "example.com/acme/checks"
	_ "example.com/acme/drivers"
)

// Charge bills one customer, fee included.
func Charge(id string, cents int64) (money.Amount, error) {
	Require(id != "")
	note(uuid.NewString())
	amount, err := money.Parse(fmt.Sprint(cents))
	if err != nil {
		return money.Amount{}, err
	}
	return amount.Add(r.Fee(amount)), nil
}
