package org.phoneflow.hid;

import android.inputmethodservice.InputMethodService;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;

/** Optional, manually selected physical keyboard decoder. Never submits. */
public final class PhysicalInput extends InputMethodService {
    private final Decoder decoder = new Decoder();
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable expire = decoder::reset;

    private void clearFrame() {
        timer.removeCallbacks(expire);
        decoder.reset();
    }

    @Override public void onStartInput(EditorInfo info, boolean restarting) {
        clearFrame();
        super.onStartInput(info, restarting);
    }

    @Override public void onFinishInput() {
        clearFrame();
        super.onFinishInput();
    }

    @Override public void onDestroy() {
        clearFrame();
        super.onDestroy();
    }

    private static boolean authorized(EditorInfo info) {
        if (info == null || (info.inputType & InputType.TYPE_MASK_CLASS) != InputType.TYPE_CLASS_TEXT)
            return false;
        int type = info.inputType & InputType.TYPE_MASK_VARIATION;
        if (type == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
            type == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
            type == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD) return false;
        return "com.xingin.xhs".equals(info.packageName) ||
            "com.ss.android.ugc.aweme".equals(info.packageName) ||
            "com.tencent.mm".equals(info.packageName);
    }

    private boolean framed(int code, KeyEvent event) {
        InputDevice device = event.getDevice();
        if (code < KeyEvent.KEYCODE_F1 || code > KeyEvent.KEYCODE_F12 || device == null ||
                device.isVirtual() || !event.isFromSource(InputDevice.SOURCE_KEYBOARD)) return false;
        String name = device.getName();
        // Android can merge the two EventHub nodes and retain the first node's name.
        return "PhoneFlow Bench Pointer".equals(name) || "PhoneFlow Bench Pointer Keyboard".equals(name) ||
            ("PhoneFlow Bench Pointer Mouse".equals(name) && device.supportsSource(InputDevice.SOURCE_KEYBOARD)
                && device.supportsSource(InputDevice.SOURCE_MOUSE));
    }

    @Override public boolean onKeyDown(int code, KeyEvent event) {
        if (!framed(code, event)) {
            clearFrame();
            return super.onKeyDown(code, event);
        }
        if (!authorized(getCurrentInputEditorInfo()) || event.getRepeatCount() != 0 ||
                !event.hasNoModifiers()) {
            clearFrame();
            return true;
        }
        timer.removeCallbacks(expire);
        String text = decoder.accept(event.getDeviceId(), code - KeyEvent.KEYCODE_F1, event.getEventTime());
        if (text == null) {
            timer.postDelayed(expire, 8000);
        } else {
            InputConnection connection = getCurrentInputConnection();
            if (connection != null && authorized(getCurrentInputEditorInfo())) connection.commitText(text, 1);
        }
        return true;
    }

    @Override public boolean onKeyUp(int code, KeyEvent event) {
        return framed(code, event) || super.onKeyUp(code, event);
    }
}
