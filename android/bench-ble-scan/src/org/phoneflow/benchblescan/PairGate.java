package org.phoneflow.benchblescan;

// Monotonic freshness and a single explicit user action; the board separately
// enforces its physical pairing window and actual encrypted authentication.
final class PairGate {
    static final long MAX_AGE_NS = 2_000_000_000L;
    private long fresh = -1;
    private boolean consumed;
    boolean mark(boolean exactAddress, boolean exactName, boolean hid, boolean connectable,
                 long observed, long now) {
        if(consumed || !exactAddress || !exactName || !hid || !connectable
                || observed < 0 || now < observed || now-observed>MAX_AGE_NS) return false;
        fresh = Math.max(fresh, observed);
        return true;
    }
    boolean eligible(long now) {
        return !consumed && fresh >= 0 && now>=fresh && now-fresh<=MAX_AGE_NS;
    }
    boolean consume(long now) {
        if(!eligible(now))return false;
        consumed=true; fresh=-1; return true;
    }
    void invalidate(){fresh=-1;}
    boolean consumed(){return consumed;}
}
