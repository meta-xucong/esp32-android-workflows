package org.phoneflow.hidcal;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.widget.TextView;

/** Only the last mouse point on our own neutral surface. No storage or permissions. */
public final class Measure extends Activity {
    private TextView view;
    private int x, y, down, up, startX, startY;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        view = new TextView(this);
        view.setGravity(Gravity.CENTER);
        view.setTextSize(19);
        view.setText("蓝牙鼠标校准中\n仅在本页面记录当前落点\n按返回键退出");
        setContentView(view);
    }

    private boolean update(MotionEvent ev) {
        InputDevice dev = ev.getDevice();
        if (!ev.isFromSource(InputDevice.SOURCE_MOUSE) || dev == null || dev.isVirtual()) return false;
        String name = dev.getName();
        if (!"PhoneFlow Bench Pointer".equals(name) &&
                !"PhoneFlow Bench Pointer Mouse".equals(name)) return false;
        x = Math.round(ev.getRawX());
        y = Math.round(ev.getRawY());
        if (ev.getActionMasked() == MotionEvent.ACTION_DOWN) {
            ++down;
            startX = x;
            startY = y;
        }
        if (ev.getActionMasked() == MotionEvent.ACTION_UP) ++up;
        view.setContentDescription("position "+x+" "+y+" "+down+" "+up+" "+startX+" "+startY);
        view.setText("蓝牙鼠标校准中\n当前落点  "+x+" × "+y+"\n按下 "+down+" 次    松开 "+up+" 次\n按返回键退出");
        return true;
    }

    @Override public boolean dispatchTouchEvent(MotionEvent e) {
        return update(e) || super.dispatchTouchEvent(e);
    }
    @Override public boolean dispatchGenericMotionEvent(MotionEvent e) {
        return update(e) || super.dispatchGenericMotionEvent(e);
    }
}
