package org.phoneflow.cast;

import android.content.ComponentName;
import android.graphics.*;
import android.os.*;
import android.view.*;
import android.widget.TextView;
import org.json.JSONObject;

/** Installed only by --cast-exercise. No network, commands or input injection.
 * One local house ad then one canvas card per selected app, on distinct launches.
 * Never collect, store or forward touches. Finger input stops the session. */
final class PopupExercise implements Reader.Exercise {
    private final Reader reader;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final WindowManager windows;
    private final int[] rounds={0,0};
    private final long limit=SystemClock.elapsedRealtime()+30*60_000;
    private boolean fromHome,stopped;
    private ComponentName owner;
    private volatile String shown="",report="ready";
    private View layer;
    private long until;
    private int index;
    private final Runnable present=this::present;
    private final Runnable tick=this::tick;
    PopupExercise(Reader r){reader=r;windows=r.getSystemService(WindowManager.class);}
    public void summary(JSONObject state,String app) throws Exception{
        String active=shown;
        if(!active.isEmpty() && active.equals(app))state.put("viewer_layer",true);
        state.put("trial_status",report);
    }
    public void touch(){if(layer!=null || owner!=null)stop();}
    public void stop(){stopped=true;fromHome=false;clear("stopped");}
    public void changed(ComponentName next,boolean launcher){
        if(stopped)return;
        if(launcher){clear("left");fromHome=true;return;}
        if(next==null){clear("interrupted");fromHome=false;return;}
        if(next.equals(owner))return;
        if(owner!=null)clear("left");
        if(!fromHome)return;
        String pkg=next.getPackageName();
        int slot=Reader.APPS[0].equals(pkg)?0:Reader.APPS[1].equals(pkg)?1:-1;
        if(slot<0){fromHome=false;return;}
        // The test harness may never cover private conversations, editors
        // or other activities. These are the two public launcher surfaces.
        if(!(next.getClassName().equals("com.xingin.xhs.index.v2.IndexActivityV2") ||
             next.getClassName().equals("com.ss.android.ugc.aweme.main.MainActivity")))return;
        fromHome=false;
        if(rounds[slot]>=2 || SystemClock.elapsedRealtime()>=limit)return;
        index=slot;owner=next;
        ui.postDelayed(present,650);
    }
    private void clear(String why){
        ui.removeCallbacks(present);ui.removeCallbacks(tick);
        owner=null;shown="";
        if(layer==null)return;
        report=(rounds[index]==1?"promo_":"canvas_")+why;
        View old=layer;layer=null;
        try{windows.removeViewImmediate(old);}catch(RuntimeException ignored){}
    }
    private void present(){
        if(stopped || owner==null || !reader.trialReady(owner)){owner=null;return;}
        boolean ad=rounds[index]==0;
        View view=ad?new Promo():new Card();
        view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        WindowManager.LayoutParams params=new WindowManager.LayoutParams(-1,-1,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,PixelFormat.TRANSLUCENT);
        try{windows.addView(view,params);}catch(RuntimeException denied){report="unavailable";return;}
        layer=view;rounds[index]++;
        shown=owner.getPackageName();report=ad?"promo_visible":"canvas_visible";
        until=SystemClock.elapsedRealtime()+(ad?15_000:65_000);
        tick();
    }
    private void tick(){
        if(layer==null)return;
        if(!reader.trialReady(owner)){clear("interrupted");return;}
        long left=until-SystemClock.elapsedRealtime();
        if(left<=0){clear("timeout");return;}
        if(layer instanceof Promo)((Promo)layer).countdown((left+999)/1000);
        ui.postDelayed(tick,350);
    }
    private boolean physical(MotionEvent e){
        InputDevice d=e.getDevice();
        if(!e.isFromSource(InputDevice.SOURCE_MOUSE) || d==null || d.isVirtual() ||
                !d.getName().matches("PhoneFlow Bench Pointer( Mouse)?")){
            if(e.getActionMasked()==MotionEvent.ACTION_UP)stop();
            return false;
        }
        return true;
    }
    private final class Promo extends TextView {
        long seconds=-1;
        Promo(){
            super(reader);
            setGravity(Gravity.CENTER);setTextSize(20);setTextColor(Color.WHITE);
            setBackgroundColor(0xfc103642);
        }
        void countdown(long sec){
            if(seconds==sec)return;
            seconds=sec;
            setText("PhoneFlow  本机测试 · 广告\n\n口袋摄影练习\n\n每天换个角度看风景\n今天试试把地平线放在下三分之一\n\n"+sec+" 秒后自动关闭");
        }
        @Override public boolean onTouchEvent(MotionEvent e){physical(e);return true;}
    }
    /** No TextView, Button, accessibility children or click listener. */
    private final class Card extends View {
        final Paint ink=new Paint(Paint.ANTI_ALIAS_FLAG);
        final RectF button=new RectF();
        boolean pressed;
        Card(){super(reader);ink.setTextAlign(Paint.Align.CENTER);}
        void line(Canvas c,String text,float y,float size,int color){
            ink.setColor(color);ink.setTextSize(size);c.drawText(text,getWidth()/2f,y,ink);
        }
        @Override protected void onDraw(Canvas c){
            float w=getWidth(),y=getHeight()/2f;
            c.drawColor(0xdd0a1827);
            ink.setColor(Color.WHITE);
            c.drawRoundRect(.09f*w,y-.42f*w,.91f*w,y+.42f*w,.04f*w,.04f*w,ink);
            line(c,"PhoneFlow · 本机测试",y-.27f*w,.039f*w,0xff32654d);
            line(c,"换个角度看春天",y-.11f*w,.065f*w,0xff142338);
            line(c,"试试从一朵花的高度看世界",y+.015f*w,.044f*w,0xff304f60);
            button.set(.22f*w,y+.15f*w,.78f*w,y+.32f*w);
            ink.setColor(0xff126957);c.drawRoundRect(button,.06f*w,.06f*w,ink);
            line(c,"关闭",y+.255f*w,.055f*w,Color.WHITE);
        }
        @Override public boolean onTouchEvent(MotionEvent e){
            if(!physical(e))return true;
            boolean hit=button.contains(e.getX(),e.getY());
            if(e.getActionMasked()==MotionEvent.ACTION_DOWN)pressed=hit;
            if(e.getActionMasked()==MotionEvent.ACTION_CANCEL)pressed=false;
            if(e.getActionMasked()==MotionEvent.ACTION_UP){
                if(pressed && hit && layer==this)clear("mouse_closed");
                pressed=false;
            }
            return true;
        }
    }
}
