package org.phoneflow.input;

import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;

import com.android.uiautomator.core.UiObject;
import com.android.uiautomator.core.UiSelector;
import com.android.uiautomator.testrunner.UiAutomatorTestCase;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.UUID;

/** One invocation writes one focused editor. No IME, clipboard, or submit action. */
@SuppressWarnings("deprecation")
public final class FocusedInput extends UiAutomatorTestCase {
    private static final class Editor extends UiObject {
        Editor(String app, boolean local) {
            super(selector(app, local));
        }

        private static UiSelector selector(String app, boolean local) {
            UiSelector selector = new UiSelector().packageName(app).enabled(true).focused(true);
            if (local) {
                return selector.resourceIdMatches(".*:id/.*search.*")
                        .classNameMatches(".*(EditText|AutoCompleteTextView)");
            }
            return selector.classNameMatches(".*EditText");
        }

        AccessibilityNodeInfo current() {
            return findAccessibilityNodeInfo(0);
        }
    }

    private static boolean empty(AccessibilityNodeInfo field) {
        CharSequence text = field.getText();
        return field.isShowingHintText() || text == null || text.length() == 0;
    }

    private static void set(AccessibilityNodeInfo field, String value) {
        Bundle data = new Bundle();
        data.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value);
        assertTrue("set", field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, data));
    }

    /** No caller-supplied text. An old helper without this method cannot perform a plain write. */
    public void testDraft() throws Exception {
        String app = new BufferedReader(new InputStreamReader(System.in, "UTF-8")).readLine();
        assertTrue("app", "com.xingin.xhs".equals(app) || "com.ss.android.ugc.aweme".equals(app));
        AccessibilityNodeInfo field = new Editor(app, false).current();
        assertNotNull("editor", field);
        DraftProbe.exercise(new DraftProbe.Field() {
            private boolean current() {
                return field.refresh() && app.contentEquals(field.getPackageName())
                        && field.isEditable() && field.isEnabled() && field.isFocused()
                        && !field.isPassword() && field.isVisibleToUser();
            }

            public boolean empty() {
                return current() && FocusedInput.empty(field);
            }

            public boolean holds(String sample) {
                return current() && !field.isShowingHintText() && field.getText() != null
                        && sample.contentEquals(field.getText());
            }

            public void replace(String value) {
                Bundle data = new Bundle();
                data.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value);
                field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, data);
                SystemClock.sleep(240);
            }
        }, "青山微风，中文测试" + UUID.randomUUID().toString().substring(0, 6));
    }

    public void testWrite() throws Exception {
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
        String app = input.readLine();
        String value = input.readLine();
        boolean local = "true".equals(getParams().getString("local"));
        assertTrue("input", app != null && value != null && !value.isEmpty());
        if (local) {
            assertTrue("local", "com.android.settings.intelligence".equals(app)
                    || "com.android.settings".equals(app));
        }
        AccessibilityNodeInfo field = new Editor(app, local).current();
        assertNotNull("editor", field);
        assertTrue("focus", app.contentEquals(field.getPackageName()) && field.isFocused()
                && field.isEditable() && !field.isPassword());
        assertTrue("draft", empty(field));
        set(field, value);
        if (local) {
            // Only this explicit Settings exercise reads back and clears its own sample.
            SystemClock.sleep(180);
            assertTrue("read", field.refresh() && field.isFocused() && !field.isShowingHintText()
                    && value.contentEquals(field.getText()));
            set(field, "");
            SystemClock.sleep(100);
            assertTrue("clear", field.refresh() && empty(field));
        }
    }
}
