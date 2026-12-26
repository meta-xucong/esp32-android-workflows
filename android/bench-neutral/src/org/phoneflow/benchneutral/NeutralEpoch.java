package org.phoneflow.benchneutral;

/** Pure local activity state. Every callback invalidates an earlier zero baseline. */
final class NeutralEpoch {
    private long epoch, sequence, moves, buttons, touchOrPen, unclassified, positiveX;
    private boolean exhausted;

    private long inc(long value) {
        if (value == Long.MAX_VALUE) {
            exhausted = true;
            return value;
        }
        return value + 1;
    }

    void changed() { epoch = inc(epoch); }
    void recordMove(boolean positive) {
        moves = inc(moves);
        if (positive) positiveX = inc(positiveX);
        changed();
    }
    void recordButton() { buttons = inc(buttons); changed(); }
    void recordTouch() { touchOrPen = inc(touchOrPen); changed(); }
    void recordUnclassified() { unclassified = inc(unclassified); changed(); }

    Snapshot snapshot() {
        sequence = inc(sequence);
        return peek();
    }
    Snapshot peek() {
        return new Snapshot(epoch, sequence, moves, buttons, touchOrPen, unclassified, positiveX, exhausted);
    }
    static final class Snapshot {
        final long epoch, sequence, moves, buttons, touchOrPen, unclassified, positiveX;
        final boolean exhausted;
        Snapshot(long e, long s, long m, long b, long t, long u, long x, boolean bad) {
            epoch=e; sequence=s; moves=m; buttons=b; touchOrPen=t; unclassified=u;
            positiveX=x; exhausted=bad;
        }
        boolean zero() {
            return !exhausted && moves==0 && buttons==0 && touchOrPen==0
                && unclassified==0 && positiveX==0;
        }
    }
}
