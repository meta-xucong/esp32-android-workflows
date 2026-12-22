package org.phoneflow.input;

/** One sample, on one node. Only our exact sample can ever be cleared. */
final class DraftProbe {
    interface Field {
        boolean empty();
        boolean holds(String sample);
        void replace(String value);
    }

    static void exercise(Field field, String sample) {
        if (sample == null || sample.isEmpty() || !field.empty()) {
            throw new IllegalStateException("draft-in-use");
        }
        try {
            field.replace(sample);
            if (!field.holds(sample)) {
                throw new IllegalStateException("draft-read");
            }
            field.replace("");
            if (field.empty()) {
                return;
            }
        } catch (RuntimeException ex) {
            // The editor may have accepted the action before reporting an error.
            if (field.holds(sample)) {
                field.replace("");
            }
            throw ex;
        }
        // One correction for a clear that did not take effect. Never type again.
        if (field.holds(sample)) {
            field.replace("");
            if (field.empty()) {
                return;
            }
        }
        throw new IllegalStateException("draft-clear");
    }
}
