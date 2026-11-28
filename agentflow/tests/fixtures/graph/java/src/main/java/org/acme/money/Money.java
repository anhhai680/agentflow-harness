package org.acme.money;

/** An amount of money in cents. */
public final class Money {
    private final long cents;

    private Money(long cents) {
        this.cents = cents;
    }

    /** The amount of the given cents. */
    public static Money of(long cents) {
        return new Money(cents);
    }

    public long cents() {
        return cents;
    }
}
