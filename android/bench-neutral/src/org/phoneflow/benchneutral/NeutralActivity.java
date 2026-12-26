package org.phoneflow.benchneutral;

import android.app.Activity;
import android.app.KeyguardManager;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.display.DisplayManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.view.Display;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.security.SecureRandom;

/** Native, visibly dedicated lab surface. No capture of other apps, no input injection. */
public final class NeutralActivity extends Activity {
    // Only read on the main looper, including provider queries.
    static NeutralActivity current;
    private final NeutralEpoch epoch = new NeutralEpoch();
    private final NeutralCategories categories = new NeutralCategories();
    private final NeutralGestures gestures = new NeutralGestures();
    private final Handler main = new Handler(Looper.getMainLooper());
    private String nonce;
    private TextView marker;
    private Surface surface;
    private DisplayManager displays;
    private boolean resumed, started, registered, displayRegistered;
    private int priorMouseDevice = Integer.MIN_VALUE;
    private float priorX;
    private boolean mousePrior;

    private static String randomNonce() {
        byte[] data = new byte[16];
        new SecureRandom().nextBytes(data);
        StringBuilder hex = new StringBuilder(32);
        boolean nonzero = false;
        for (byte value : data) {
            int b = value & 255; nonzero |= b != 0;
            hex.append("0123456789abcdef".charAt(b >>> 4));
            hex.append("0123456789abcdef".charAt(b & 15));
        }
        return nonzero ? hex.toString() : null;
    }

    private final BroadcastReceiver screenEvents = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { changed(); }
    };
    private final DisplayManager.DisplayListener displayEvents = new DisplayManager.DisplayListener() {
        @Override public void onDisplayAdded(int id) { changed(); }
        @Override public void onDisplayRemoved(int id) { changed(); }
        @Override public void onDisplayChanged(int id) { changed(); }
    };

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        nonce = randomNonce(); current = this;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        surface = new Surface(this);
        surface.setOrientation(LinearLayout.VERTICAL);
        surface.setPadding(36, 36, 36, 36);
        TextView title = new TextView(this);
        title.setText("PhoneFlow Neutral Native Lab — no business actions");
        title.setTextSize(20f);
        marker = new TextView(this);
        marker.setTextSize(14f);
        TextView help = new TextView(this);
        help.setText("Observe only. Leave this screen visible. Relaunch creates a new instance. "
                + "Source counters are not proof of physical or Bluetooth input.");
        surface.addView(title); surface.addView(marker); surface.addView(help);
        GestureSurface targets=new GestureSurface(this);
        surface.addView(targets,new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,0,1f));
        setContentView(surface);
        displays = (DisplayManager)getSystemService(DISPLAY_SERVICE);
        IntentFilter filter = new IntentFilter(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON); filter.addAction(Intent.ACTION_USER_PRESENT);
        try {
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(screenEvents, filter, Context.RECEIVER_NOT_EXPORTED);
            else registerReceiver(screenEvents, filter);
            registered = true;
            if (displays != null) {
                displays.registerDisplayListener(displayEvents, main); displayRegistered = true;
            }
        } catch (RuntimeException ignored) {
            // Missing event coverage is fail-closed; snapshot marks it unavailable.
        }
        changed();
    }

    @Override protected void onStart() { super.onStart(); started = true; changed(); }
    @Override protected void onResume() { super.onResume(); resumed = true; changed(); }
    @Override protected void onPause() { resumed = false; changed(); super.onPause(); }
    @Override protected void onStop() { started = false; changed(); super.onStop(); }
    @Override protected void onDestroy() {
        resumed = false; started = false;
        if (current == this) current = null;
        try {
            if (registered) unregisterReceiver(screenEvents);
        } finally {
            try { if (displayRegistered) displays.unregisterDisplayListener(displayEvents); }
            finally { registered = displayRegistered = false; super.onDestroy(); }
        }
    }
    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus); mousePrior=false; changed();
    }

    private final class Surface extends LinearLayout {
        Surface(Context c) { super(c); }
        @Override protected void onWindowVisibilityChanged(int visibility) {
            super.onWindowVisibilityChanged(visibility); changed();
        }
        @Override protected void onVisibilityChanged(View changedView, int visibility) {
            super.onVisibilityChanged(changedView, visibility); changed();
        }
    }

    private void changed() { epoch.changed(); mousePrior=false; gestures.interrupted(); refresh(); }

    /** Two fixed native targets; no click listener, application action or text input. */
    private final class GestureSurface extends View {
        private final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        GestureSurface(Context c){super(c);setFocusable(true);setContentDescription("Neutral observation only: targets A and B");}
        @Override protected void onDraw(Canvas canvas){
            super.onDraw(canvas);
            float w=getWidth(),h=getHeight();
            paint.setColor(0xffdbeafe);canvas.drawRect(.10f*w,.30f*h,.40f*w,.70f*h,paint);
            paint.setColor(0xffdcfce7);canvas.drawRect(.60f*w,.30f*h,.90f*w,.70f*h,paint);
            paint.setColor(0xff111827);paint.setTextSize(Math.min(w,h)*.09f);
            paint.setTextAlign(Paint.Align.CENTER);canvas.drawText("A",.25f*w,.52f*h,paint);canvas.drawText("B",.75f*w,.52f*h,paint);
        }
        @Override protected void onSizeChanged(int w,int h,int oldw,int oldh){super.onSizeChanged(w,h,oldw,oldh);gestures.interrupted();}
        private void observe(MotionEvent event,int type){
            if(!isMouse(event)||getWidth()<=0||getHeight()<=0||!isShown()) {gestures.otherSource();return;}
            // Historical/coalesced motion cannot prove a stationary hold; no
            // gesture candidate survives a sample whose full path is absent.
            if(event.getHistorySize()!=0){gestures.otherSource();return;}
            gestures.record(type,event.getDeviceId(),event.getEventTime(),event.getX()/getWidth(),event.getY()/getHeight(),
                    event.getButtonState(),event.getActionButton(),event.getAxisValue(MotionEvent.AXIS_VSCROLL),event.getAxisValue(MotionEvent.AXIS_HSCROLL));
        }
        @Override public boolean onTouchEvent(MotionEvent event){
            switch(event.getActionMasked()){
            case MotionEvent.ACTION_DOWN:observe(event,NeutralGestures.DOWN);break;
            case MotionEvent.ACTION_UP:observe(event,NeutralGestures.UP);break;
            case MotionEvent.ACTION_MOVE:observe(event,NeutralGestures.MOVE);break;
            case MotionEvent.ACTION_CANCEL:gestures.interrupted();break;
            default:gestures.otherSource();
            }
            return true;
        }
        @Override public boolean onGenericMotionEvent(MotionEvent event){
            switch(event.getActionMasked()){
            case MotionEvent.ACTION_BUTTON_PRESS:observe(event,NeutralGestures.BUTTON_PRESS);return true;
            case MotionEvent.ACTION_BUTTON_RELEASE:observe(event,NeutralGestures.BUTTON_RELEASE);return true;
            case MotionEvent.ACTION_SCROLL:observe(event,NeutralGestures.SCROLL);return true;
            default:return super.onGenericMotionEvent(event);
            }
        }
    }

    private void refresh() {
        if (marker == null) return;
        // Snapshot sequence is consumed only when the provider samples it.
        NeutralEpoch.Snapshot s=epoch.peek();
        marker.setText(nonce == null ? "PF-NATIVE unavailable"
                  : "PF-NATIVE "+nonce+" M "+s.moves+" B "+s.buttons+" T "+s.touchOrPen
                  +" U "+s.unclassified+" X "+s.positiveX+" E "+s.epoch);
    }

    private boolean isMouse(MotionEvent e) {
        if ((e.getSource() & InputDevice.SOURCE_MOUSE) != InputDevice.SOURCE_MOUSE
                || e.getPointerCount() != 1 || e.getToolType(0) != MotionEvent.TOOL_TYPE_MOUSE) return false;
        InputDevice device=e.getDevice();
        // These are native source classifications, never proof of provenance/injection.
        return device != null && !device.isVirtual();
    }
    private void genericCount(MotionEvent e) {
        if (!isMouse(e)) { unknown(NeutralCategories.OTHER_SOURCE); mousePrior=false; return; }
        categories.mouse(e.getDeviceId());
        int action=e.getActionMasked();
        if (e.getButtonState()!=0 || action==MotionEvent.ACTION_BUTTON_PRESS || action==MotionEvent.ACTION_BUTTON_RELEASE) {
            epoch.recordButton(); mousePrior=false; return;
        }
        if (action!=MotionEvent.ACTION_MOVE && action!=MotionEvent.ACTION_HOVER_MOVE) {
            // Preserve original unknown aggregate; diagnostic categories alone do not admit delivery.
            int kind=action==MotionEvent.ACTION_HOVER_ENTER?NeutralCategories.HOVER_ENTER:
                action==MotionEvent.ACTION_HOVER_EXIT?NeutralCategories.HOVER_EXIT:
                action==MotionEvent.ACTION_SCROLL?NeutralCategories.SCROLL:NeutralCategories.OTHER_MOUSE;
            unknown(kind); mousePrior=false; return;
        }
        float relative = e.getAxisValue(MotionEvent.AXIS_RELATIVE_X), x=e.getX();
        boolean positive = relative > 0 || (relative == 0 && mousePrior
                && priorMouseDevice==e.getDeviceId() && x>priorX);
        priorX=x; priorMouseDevice=e.getDeviceId(); mousePrior=true;
        epoch.recordMove(positive);
    }
    @Override public boolean dispatchGenericMotionEvent(MotionEvent e) {
        if(!isMouse(e))gestures.interrupted();
        genericCount(e); refresh();
        return super.dispatchGenericMotionEvent(e);
    }
    @Override public boolean dispatchTouchEvent(MotionEvent e) {
        if(!isMouse(e))gestures.interrupted();
        if (isMouse(e)) {categories.mouse(e.getDeviceId());epoch.recordButton();}
        else if (e.isFromSource(InputDevice.SOURCE_TOUCHSCREEN) || e.isFromSource(InputDevice.SOURCE_STYLUS))
            epoch.recordTouch();
        else unknown(NeutralCategories.OTHER_SOURCE);
        mousePrior=false;
        refresh(); return super.dispatchTouchEvent(e);
    }
    @Override public boolean dispatchKeyEvent(android.view.KeyEvent e) {
        gestures.interrupted();
        unknown(NeutralCategories.KEY); mousePrior=false;
        refresh(); return super.dispatchKeyEvent(e);
    }

    private void unknown(int kind){categories.record(kind);epoch.recordUnclassified();}

    /** Independent diagnostic only; does not consume the main snapshot sequence. */
    Object[] localCategories() {
        NeutralEpoch.Snapshot s=epoch.peek();
        return new Object[]{1,"native_lab_categories",nonce==null?"":nonce,
            SystemClock.elapsedRealtimeNanos(),s.epoch,s.unclassified,
            categories.get(NeutralCategories.HOVER_ENTER),categories.get(NeutralCategories.HOVER_EXIT),
            categories.get(NeutralCategories.SCROLL),categories.get(NeutralCategories.KEY),
            categories.get(NeutralCategories.OTHER_MOUSE),categories.get(NeutralCategories.OTHER_SOURCE),
            categories.mouseChanges(),flag(!s.exhausted&&categories.consistent(s.unclassified))};
    }

    /** New independent, non-authorizing diagnostic schema; counters only. */
    Object[] localGestures() {
        long[] g=gestures.counts();
        return new Object[]{1,"native_lab_gestures",nonce==null?"":nonce,epoch.peek().epoch,
            SystemClock.elapsedRealtimeNanos(),g[0],g[1],g[2],g[3],g[4],g[5],g[6],g[7],g[8],g[9],g[10],
            flag(gestures.active()),flag(gestures.exhausted()),0,0};
    }

    /** Run only on main looper. No raw identifiers or coordinates returned. */
    Object[] localSnapshot() {
        PowerManager power=(PowerManager)getSystemService(POWER_SERVICE);
        KeyguardManager lock=(KeyguardManager)getSystemService(KEYGUARD_SERVICE);
        Display display=surface==null?null:surface.getDisplay();
        boolean awake=power!=null && power.isInteractive();
        boolean displayOn=display!=null && display.getState()==Display.STATE_ON;
        boolean secure=lock==null || lock.isDeviceSecure();
        boolean unlocked=lock!=null && !lock.isKeyguardLocked() && !lock.isDeviceLocked();
        boolean foreground=current==this && started && resumed && hasWindowFocus() &&
                !isInMultiWindowMode() && !isInPictureInPictureMode();
        boolean visible=surface!=null && surface.isAttachedToWindow() &&
                surface.isShown() && surface.getWindowVisibility()==View.VISIBLE &&
                surface.getWidth()>0 && surface.getHeight()>0 && foreground;
        NeutralEpoch.Snapshot s=epoch.snapshot();
        boolean callbacks=registered && displayRegistered && nonce!=null && !s.exhausted;
        return new Object[]{1,"native_lab_prototype",nonce==null?"":nonce,s.sequence,
                SystemClock.elapsedRealtimeNanos(),s.epoch,flag(callbacks),
                0, // continuity_verified is deliberately false: needs real lifecycle evidence
                flag(awake),flag(displayOn),flag(secure),flag(unlocked),flag(foreground),
                flag(visible),s.moves,s.buttons,s.touchOrPen,s.unclassified,s.positiveX,
                flag(s.zero())};
    }
    private static int flag(boolean value){ return value?1:0; }
}
