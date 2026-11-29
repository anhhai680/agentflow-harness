package org.acme.core;

/** Preconditions. */
public final class Checks {
    private Checks() {
    }

    /** Fails when a condition does not hold. */
    public static void require(boolean ok) {
        if (!ok) {
            throw new IllegalArgumentException("required");
        }
    }
}
