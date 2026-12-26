package org.phoneflow.benchneutral;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** Read-only snapshot of this lab activity, not an Android accessibility/data service. */
public final class NeutralStateProvider extends ContentProvider {
    static final String[] COLUMNS={"version","source_kind","instance_nonce","sequence",
            "native_elapsed_ns","epoch","callbacks_registered","continuity_verified",
            "awake","display_on","secure","unlocked","foreground","visible",
            "mouse_moves","mouse_buttons","touch_pen","unclassified","positive_x","zero"};
    static final String[] CATEGORY_COLUMNS={"version","source_kind","instance_nonce","native_elapsed_ns","epoch","unclassified","hover_enter","hover_exit","scroll","key","other_mouse","other_source","mouse_source_changes","consistent"};
    static final String[] GESTURE_COLUMNS={"version","source_kind","instance_nonce","epoch","native_elapsed_ns","down","up","button_press","button_release","moves","click_candidate","hold_candidate","drag_candidate","scroll_up","scroll_down","invalid","active","exhausted","strict_receipt_eligible","execution_authorized"};
    // Android's AID_SHELL is stable system UID 2000; root and other callers are not accepted.
    private static final int SHELL_UID=2000;
    private final Handler main=new Handler(Looper.getMainLooper());

    @Override public boolean onCreate() { return true; }
    private static void authorize(Uri uri) {
        if(Binder.getCallingUid()!=SHELL_UID || uri==null ||
                !"content".equals(uri.getScheme()) ||
                !"org.phoneflow.benchneutral.state".equals(uri.getAuthority()) ||
                (!"/state".equals(uri.getEncodedPath()) && !"/categories".equals(uri.getEncodedPath()) && !"/gestures".equals(uri.getEncodedPath())) || uri.getQuery()!=null ||
                uri.getFragment()!=null)
            throw new SecurityException("not the shell lab state endpoint");
    }
    private static Object[] readOnMain(String path) {
        NeutralActivity a=NeutralActivity.current;
        return a==null?null:"/categories".equals(path)?a.localCategories():"/gestures".equals(path)?a.localGestures():a.localSnapshot();
    }
    @Override public Cursor query(Uri uri,String[] projection,String select,String[] args,String sort) {
        authorize(uri);
        if(projection!=null || select!=null || args!=null || sort!=null)
            throw new SecurityException("fixed lab schema");
        final String path=uri.getEncodedPath();
        final Object[] values;
        if(Looper.myLooper()==Looper.getMainLooper()) values=readOnMain(path);
        else {
            FutureTask<Object[]> task=new FutureTask<>(()->readOnMain(path));
            if(!main.post(task)) throw new IllegalStateException("lab main looper unavailable");
            try { values=task.get(500,TimeUnit.MILLISECONDS); }
            catch(Exception failure) {
                main.removeCallbacks(task); task.cancel(false);
                throw new IllegalStateException("fresh lab snapshot unavailable");
            }
        }
        MatrixCursor out=new MatrixCursor("/categories".equals(path)?CATEGORY_COLUMNS:"/gestures".equals(path)?GESTURE_COLUMNS:COLUMNS,values==null?0:1);
        if(values!=null) out.addRow(values);
        return out;
    }
    @Override public String getType(Uri uri) { authorize(uri); return "vnd.android.cursor.item/vnd.phoneflow.neutral"; }
    @Override public Uri insert(Uri uri,ContentValues values){throw new SecurityException("read only");}
    @Override public int delete(Uri uri,String selection,String[] args){throw new SecurityException("read only");}
    @Override public int update(Uri uri,ContentValues values,String selection,String[] args){throw new SecurityException("read only");}
    @Override public Bundle call(String method,String arg,Bundle extras){throw new SecurityException("read only");}
}
