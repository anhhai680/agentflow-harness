package org.acme.billing;

import java.util.*;
import org.acme.money.Money;
import org.acme.core.*;
import static org.acme.core.Checks.require;

/** Bills one customer. */
public class Biller {
    private final Ledger ledger = new Ledger();
    private final List<Long> history = new ArrayList<>();

    /** Bills an amount in cents, tax included. */
    public Money bill(long cents) {
        require(cents > 0);
        ledger.record(cents);
        history.add(cents);
        return Money.of(cents + Tax.rate());
    }
}
