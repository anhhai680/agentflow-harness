package money

// Amount is a sum of money in cents.
type Amount struct {
	cents int64
}

// Add returns the sum of two amounts.
func (a Amount) Add(b Amount) Amount {
	return Amount{cents: a.cents + b.cents}
}
