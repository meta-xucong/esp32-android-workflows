package org.phoneflow.input;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** JDK-only tests of the exact write/clear algorithm shipped to Android. */
public final class DraftProbeTest {
    private static final String SAMPLE = "青山微风，中文测试abcdef";

    private static final class Field implements DraftProbe.Field {
        String text = "";
        String mode;
        boolean focused = true;
        List<String> changes = new ArrayList<>();

        Field(String mode) {
            this.mode = mode;
        }

        public boolean empty() {
            return focused && text.isEmpty();
        }

        public boolean holds(String sample) {
            return focused && text.equals(sample);
        }

        public void replace(String value) {
            changes.add(value);
            if (value.isEmpty()) {
                if (!holds(SAMPLE)) throw new AssertionError("unowned clear");
                if ("ignore-clear".equals(mode)) return;
                if ("delay".equals(mode) && changes.size() == 2) return;
                if ("replace-after-clear".equals(mode)) {
                    text = "other";
                    return;
                }
            }
            if ("reject".equals(mode)) return;
            text = value;
            if (!value.isEmpty()) {
                if ("changed".equals(mode)) text = "other";
                if ("blur".equals(mode)) focused = false;
                if ("exception".equals(mode)) throw new IllegalStateException("late error");
            }
        }
    }

    private static void scenario(String mode, String initial, boolean success, String expected, String... writes) {
        Field field = new Field(mode);
        field.text = initial;
        boolean passed = false;
        try {
            DraftProbe.exercise(field, SAMPLE);
            passed = true;
        } catch (IllegalStateException expectedFailure) {
            // Compare final content and every issued write below.
        }
        if (passed != success || !field.text.equals(expected) || !field.changes.equals(Arrays.asList(writes))) {
            throw new AssertionError(mode);
        }
    }

    public static void main(String[] args) {
        scenario("ordinary", "", true, "", SAMPLE, "");
        scenario("existing", "我的草稿", false, "我的草稿");
        scenario("same draft", SAMPLE, false, SAMPLE);
        scenario("reject", "", false, "", SAMPLE);
        scenario("changed", "", false, "other", SAMPLE);
        scenario("blur", "", false, SAMPLE, SAMPLE);
        scenario("exception", "", false, "", SAMPLE, "");
        scenario("delay", "", true, "", SAMPLE, "", "");
        scenario("ignore-clear", "", false, SAMPLE, SAMPLE, "", "");
        scenario("replace-after-clear", "", false, "other", SAMPLE, "");
        System.out.println("10 draft state transitions passed");
    }
}
