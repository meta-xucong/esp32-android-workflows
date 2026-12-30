package org.phoneflow.cast;

import android.accessibilityservice.AccessibilityService;
import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.graphics.*;
import android.media.AudioManager;
import android.os.*;
import android.provider.Settings;
import android.telecom.TelecomManager;
import android.util.Xml;
import android.view.*;
import android.view.accessibility.*;
import android.widget.TextView;
import java.io.*;
import org.json.JSONObject;
import org.xmlpull.v1.XmlSerializer;

/** No gestures, key filters, clipboard, global actions or activity launches. */
public final class Reader extends AccessibilityService {
    static volatile Reader live;
    static final String MEASURE="org.phoneflow.hidcal";
    static final String[] APPS={"com.xingin.xhs","com.ss.android.ugc.aweme","com.tencent.mm"};
    private static final class ActivityWindow {
        final ComponentName component;
        final int id;
        final boolean suspended;
        ActivityWindow(ComponentName c,int w,boolean suspended){
            component=c;id=w;this.suspended=suspended;
        }
    }
    private volatile ActivityWindow top;
    private volatile ActivityWindow permission;
    private volatile ComponentName controller;
    private final java.util.Set<ComponentName> requestPages=new java.util.HashSet<>();
    private final java.util.Set<ComponentName> settingsPages=new java.util.HashSet<>();
    private volatile Handoff handoff;
    private static final class RequestSample {
        final JSONObject window;
        final long observed,touched;
        volatile int returned=-1;
        RequestSample(JSONObject source,long when,long touch){
            window=source;observed=when;touched=touch;
        }
    }
    private volatile RequestSample lastRequest;
    private static final class Handoff {
        final ActivityWindow source,system;
        final WindowScope.Cover cover=new WindowScope.Cover();
        final long captured,opened,touched,generation;
        final String kind;
        Handoff(ActivityWindow from,long time,long touch){
            source=from;captured=time;touched=touch;
            system=null;opened=generation=0;kind=null;
        }
        Handoff(Handoff prior,ActivityWindow to,long now,long seq,String role){
            source=prior.source;captured=prior.captured;touched=prior.touched;
            system=to;opened=now;generation=seq;kind=role;
        }
    }
    private volatile long requestGeneration;
    private volatile long touch, change;
    private volatile boolean held, paused;
    private volatile boolean primary;
    private TextView badge;
    private ComponentName home;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private Meter meter;
    // The optional test implementation is absent from ordinary builds. There
    // is no protocol command to arm a session or select what is displayed.
    interface Exercise {
        void changed(ComponentName activity,boolean launcher);
        void touch();
        void stop();
        void summary(JSONObject state,String app) throws Exception;
    }
    static Class<? extends Exercise> exerciseClass(){
        try{return Class.forName("org.phoneflow.cast.PopupExercise").asSubclass(Exercise.class);}
        catch(ReflectiveOperationException ignored){return null;}
    }
    private volatile Exercise exercise;
    boolean trialReady(ComponentName owner){
        if(owner==null || !primary || live!=this || Share.live==null || permission!=null ||
                top==null || top.suspended || !owner.equals(top.component) ||
                (!APPS[0].equals(owner.getPackageName()) && !APPS[1].equals(owner.getPackageName())))return false;
        try{
            String app=owner.getPackageName();
            AccessibilityNodeInfo root=checked(app);
            try{
                if(root.getWindowId()!=top.id || !owner.equals(activity(root)))return false;
                AccessibilityNodeInfo edit=root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                if(edit!=null){
                    try{if(edit.isEditable() || edit.isPassword())return false;}finally{edit.recycle();}
                }
                int apps=0;
                for(AccessibilityWindowInfo w:getWindows()){
                    if(w.getType()==AccessibilityWindowInfo.TYPE_APPLICATION){
                        if(!w.isFocused() || !w.isActive() || w.getId()!=root.getWindowId())return false;
                        apps++;
                    }else if(w.getType()!=AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY &&
                            !edge(w,size(),new Rect()))return false;
                }
                return apps==1;
            }finally{root.recycle();}
        }catch(Exception ignored){return false;}
    }
    private long nextMeter;
    // Visible, short-lived measuring surface. No event forwarding, keyboard
    // focus, gesture generation or storage of touch coordinates.
    private final class Meter extends TextView {
        final long token=++nextMeter;
        final ComponentName owner;
        final int window;
        int x=-1,y=-1;
        long tick=-1;
        Meter(ComponentName c,int id){
            super(Reader.this);
            owner=c;window=id;
            setText("蓝牙鼠标定位中 · 触摸暂停");
            setGravity(Gravity.TOP|Gravity.CENTER_HORIZONTAL);
            setPadding(0,Math.round(getResources().getDisplayMetrics().density*45),0,0);
            setTextSize(15);setTextColor(Color.WHITE);setBackgroundColor(0x550c2034);
            setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        }
        @Override public boolean onHoverEvent(MotionEvent e){
            InputDevice d=e.getDevice();
            int action=e.getActionMasked();
            if((action==MotionEvent.ACTION_HOVER_ENTER || action==MotionEvent.ACTION_HOVER_MOVE)
                    && d!=null && !d.isVirtual()
                    && e.isFromSource(InputDevice.SOURCE_MOUSE)
                    && d.getName().matches("PhoneFlow Bench Pointer( Mouse)?")){
                x=Math.round(e.getRawX());y=Math.round(e.getRawY());tick=e.getEventTime();
            }else tick=-1;
            return true;
        }
        @Override public boolean onTouchEvent(MotionEvent e){
            touch=SystemClock.elapsedRealtime();
            paused=true;refresh();drop(this);return true;
        }
    }
    private void drop(Meter m){
        if(m==null || m!=meter)return;
        getSystemService(WindowManager.class).removeViewImmediate(m);
        meter=null;
    }
    private JSONObject measure(String app,long token) throws Exception {
        JSONObject result=new JSONObject();
        Meter m=meter;
        if(token!=0){
            if(m==null || token!=m.token)return result;
            drop(m);
        }else if(m!=null)return result;
        boolean negative="org.phoneflow.cast.RequestChoice".equals(app);
        JSONObject info=negative?state():null;
        if(negative && !info.has("plain_negative"))return result;
        AccessibilityNodeInfo root=negative?getRootInActiveWindow():checked(app);
        if(root==null)return result;
        try{
            ComponentName c=negative?new ComponentName(getPackageName(),app):activity(root);
            if(negative){
                if(root.getWindowId()!=info.getJSONObject("plain_negative").getInt("front"))return result;
                app=getPackageName();
            }
            if(c==null || root.getWindowId()<0 || !app.equals(c.getPackageName()))return result;
            AccessibilityNodeInfo focus=root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
            if(focus!=null){
                try{if(focus.isPassword())return result;}finally{focus.recycle();}
            }
            if(token==0){
                Meter next=new Meter(c,root.getWindowId());
                WindowManager.LayoutParams params=new WindowManager.LayoutParams(-1,-1,
                    WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE|WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                    PixelFormat.TRANSLUCENT);
                getSystemService(WindowManager.class).addView(next,params);
                meter=next;
                ui.postDelayed(()->drop(next),2600);
                return result.put("id",next.token);
            }
            if(!m.owner.equals(c) || m.window!=root.getWindowId() ||
                    !WindowScope.fresh(m.tick,SystemClock.uptimeMillis()))return result;
            return result.put("id",token).put("x",m.x).put("y",m.y);
        }finally{root.recycle();}
    }
    JSONObject mouse(String app,long token){
        java.util.concurrent.FutureTask<JSONObject> task=new java.util.concurrent.FutureTask<>(()->measure(app,token));
        ui.post(task);
        try{return task.get(1100,java.util.concurrent.TimeUnit.MILLISECONDS);}
        catch(Exception ignored){task.cancel(false);return new JSONObject();}
    }

    private void handlers(Intent intent,java.util.Set<ComponentName> result){
        try{
            for(ResolveInfo item:getPackageManager().queryIntentActivities(intent,PackageManager.MATCH_SYSTEM_ONLY)){
                ActivityInfo a=item.activityInfo;
                if(a==null || a.applicationInfo==null ||
                        (a.applicationInfo.flags & android.content.pm.ApplicationInfo.FLAG_SYSTEM)==0)continue;
                result.add(new ComponentName(a.packageName,a.name));
                if(a.targetActivity!=null)result.add(new ComponentName(a.packageName,a.targetActivity));
            }
        }catch(RuntimeException ignored){}
    }
    @Override protected void onServiceConnected(){
        requestPages.clear();settingsPages.clear();handoff=null;controller=null;
        handlers(new Intent("android.content.pm.action.REQUEST_PERMISSIONS"),requestPages);
        handlers(new Intent("android.intent.action.MANAGE_APP_PERMISSIONS"),settingsPages);
        handlers(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                 android.net.Uri.fromParts("package",getPackageName(),null)),settingsPages);
        // Resolve the platform's handler, never a package guessed from a title.
        try{
            Intent ask=new Intent("android.content.pm.action.REQUEST_PERMISSIONS");
            int system=PackageManager.MATCH_SYSTEM_ONLY;
            java.util.List<ResolveInfo> matches=getPackageManager().queryIntentActivities(ask,
                    system|PackageManager.MATCH_DEFAULT_ONLY);
            if(matches.isEmpty())matches=getPackageManager().queryIntentActivities(ask,system);
            if(matches.size()==1){
                ActivityInfo a=matches.get(0).activityInfo;
                controller=new ComponentName(a.packageName,a.name);
            }
        }catch(RuntimeException ignored){controller=null;}
        Reader prior=live;
        Share s=Share.live;
        if(prior!=null && prior!=this){
            if(s!=null)s.readerGone(prior,prior.human());
            prior.hide();
        }
        live=this;
        if(s!=null)s.readerBack(this);
    }
    void handback(){touch=SystemClock.elapsedRealtime();}
    @Override public void onInterrupt(){paused=true;}
    @Override public void onDestroy(){
        if(live==this){
            live=null;
            Share s=Share.live;
            if(s!=null)s.readerGone(this,human());
            hide();
        }
        super.onDestroy();
    }
    void show(boolean trial){
        Intent i=new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
        ResolveInfo a=getPackageManager().resolveActivity(i,PackageManager.MATCH_DEFAULT_ONLY);
        if(a!=null && !"android".equals(a.activityInfo.packageName))
            home=new ComponentName(a.activityInfo.packageName,a.activityInfo.name);
        paused=held=false;touch=0;top=null;lastRequest=null;
        UserManager users=getSystemService(UserManager.class);
        primary=users.isSystemUser() && users.getUserProfiles().size()==1;
        badge=new TextView(this){
            @Override public boolean onTouchEvent(MotionEvent e){
                if(e.isFromSource(InputDevice.SOURCE_MOUSE))return true;
                if(e.getActionMasked()==MotionEvent.ACTION_OUTSIDE){
                    if(e.isFromSource(InputDevice.SOURCE_TOUCHSCREEN))touch=SystemClock.elapsedRealtime();
                    return false;
                }
                return super.onTouchEvent(e);
            }
        };
        badge.setTextColor(Color.WHITE);
        badge.setTextSize(12);badge.setPadding(8,6,8,6);
        badge.setOnClickListener(v->{paused=!paused;refresh();});
        refresh();
        WindowManager.LayoutParams p=new WindowManager.LayoutParams(-2,-2,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL |
            WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH,PixelFormat.TRANSLUCENT);
        p.gravity=Gravity.END|Gravity.CENTER_VERTICAL;
        if(getSharedPreferences("view",0).getBoolean("stay",false))p.flags|=WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        getSystemService(WindowManager.class).addView(badge,p);
        if(trial && primary && exerciseClass()!=null){
            try{exercise=exerciseClass().getDeclaredConstructor(Reader.class).newInstance(this);}
            catch(ReflectiveOperationException ignored){exercise=null;}
        }
    }
    private void refresh(){
        badge.setText(paused?"继续":"暂停");
        badge.setBackgroundColor(paused?0xddac4016:0xbb035b64);
    }
    void hide(){
        if(exercise!=null){exercise.stop();exercise=null;}
        drop(meter);
        if(badge!=null){
            try{getSystemService(WindowManager.class).removeView(badge);}catch(RuntimeException ignored){}
            badge=null;
        }
        home=null;top=null;permission=null;handoff=null;lastRequest=null;
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent e){
        if(Share.live==null)return;
        switch(e.getEventType()){
            case AccessibilityEvent.TYPE_TOUCH_INTERACTION_START:
                held=true;handoff=null;lastRequest=null;
                if(exercise!=null)exercise.touch();
                break;
            case AccessibilityEvent.TYPE_TOUCH_INTERACTION_END:held=false;touch=SystemClock.elapsedRealtime();break;
            case AccessibilityEvent.TYPE_WINDOWS_CHANGED:
                Handoff h=handoff;
                if(h!=null && h.system==null){
                    int changes=e.getWindowChanges();
                    long when=SystemClock.elapsedRealtime();
                    if((changes&AccessibilityEvent.WINDOWS_CHANGE_REMOVED)!=0)
                        h.cover.removed(h.source.id,e.getWindowId(),when);
                    if((changes&(AccessibilityEvent.WINDOWS_CHANGE_ADDED |
                            AccessibilityEvent.WINDOWS_CHANGE_ACTIVE |
                            AccessibilityEvent.WINDOWS_CHANGE_FOCUSED))!=0 && e.getWindowId()!=h.source.id){
                        for(AccessibilityWindowInfo w:getWindows()){
                            if(w.getId()==e.getWindowId() && w.getType()==AccessibilityWindowInfo.TYPE_APPLICATION)
                                h.cover.appeared(h.source.id,w.getId(),when);
                        }
                    }
                }
                if(h!=null && h.system!=null && h.system.id==e.getWindowId() &&
                        (e.getWindowChanges()&AccessibilityEvent.WINDOWS_CHANGE_REMOVED)!=0)handoff=null;
                ActivityWindow dialog=permission;
                if(dialog!=null && dialog.id==e.getWindowId() &&
                        (e.getWindowChanges()&AccessibilityEvent.WINDOWS_CHANGE_REMOVED)!=0){
                    permission=null;change++;
                }
                ActivityWindow removed=top;
                if(removed!=null && removed.id==e.getWindowId() &&
                        (e.getWindowChanges()&AccessibilityEvent.WINDOWS_CHANGE_REMOVED)!=0){
                    top=null;change++;
                }
                break;
            case AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED:
                change++;
                String pkg=String.valueOf(e.getPackageName()),cls=String.valueOf(e.getClassName());
                if(cls.startsWith("."))cls=pkg+cls;
                ComponentName c=new ComponentName(pkg,cls);
                if(getPackageName().equals(pkg) &&
                        (cls.startsWith("android.widget.") || cls.startsWith("android.view.") ||
                         cls.startsWith("org.phoneflow.cast.Reader$") ||
                         (exercise!=null && cls.startsWith("org.phoneflow.cast.PopupExercise$"))))break;
                systemEvent(c,e.getWindowId());
                RequestSample priorRequest=lastRequest;
                if(priorRequest!=null && !pkg.equals(priorRequest.window.optString("app")) &&
                        e.getWindowId()!=priorRequest.window.optInt("front"))lastRequest=null;
                ActivityWindow last=permission;
                if(c.equals(controller) && e.getWindowId()>=0){
                    if(last==null || !WindowScope.sameOwner(last.id,e.getWindowId(),
                            last.component.getPackageName(),pkg)){
                        requestGeneration=change;
                        permission=new ActivityWindow(c,e.getWindowId(),false);
                    }
                }else if(last!=null && !WindowScope.retainRequest(last.id,e.getWindowId(),
                        last.component.getPackageName(),pkg,cls)){
                    permission=null;
                }
                if(!allowed(pkg)){
                    if(exercise!=null)exercise.changed(null,false);
                    // Transient system windows need not re-announce the app
                    // underneath on dismissal. Keep a candidate, not authority.
                    ActivityWindow prior=top;
                    top=prior!=null && prior.id>=0 ?
                        new ActivityWindow(prior.component,prior.id,true) : null;
                    return;
                }
                try{
                    getPackageManager().getActivityInfo(c,0);
                    top=new ActivityWindow(c,e.getWindowId(),false);
                    if(exercise!=null)exercise.changed(c,c.equals(home));
                }catch(Exception ignored){
                    ActivityWindow prior=top;
                    if(prior!=null&&!pkg.equals(prior.component.getPackageName()))top=null;
                }
        }
    }
    private void systemEvent(ComponentName c,int id){
        Handoff h=handoff;
        if(h==null)return;
        String pkg=c.getPackageName();
        if(h.system!=null){
            if(!WindowScope.sameOwner(h.system.id,id,h.system.component.getPackageName(),pkg) ||
                    !(h.system.component.equals(c) || WindowScope.retainRequest(h.system.id,id,
                      h.system.component.getPackageName(),pkg,c.getClassName())))handoff=null;
            return;
        }
        if(pkg.equals(h.source.component.getPackageName())){
            h.cover.appeared(h.source.id,id,SystemClock.elapsedRealtime());
            return;
        }
        long now=SystemClock.elapsedRealtime();
        boolean ask=requestPages.contains(c) || c.equals(controller);
        boolean manage=settingsPages.contains(c);
        // Some controller builds announce only the Dialog widget, or
        // announce the Activity before its window has been assigned an ID.
        // The package alone is never permission evidence.
        boolean widget=!ask && !manage && id>=0 && requestPages.stream().anyMatch(
                x->WindowScope.retainRequest(id,id,x.getPackageName(),pkg,c.getClassName()));
        if(!widget && ask==manage || id==h.source.id || h.touched!=touch ||
                now-h.captured>3500 || human()){handoff=null;return;}
        handoff=new Handoff(h,new ActivityWindow(c,id,false),now,change,
                widget?"widget":ask?"request":"settings");
    }
    private boolean hasControl(AccessibilityNodeInfo root,String role){
        String name=pkg(root)+":id/"+role;
        boolean found=false;
        for(AccessibilityNodeInfo n:root.findAccessibilityNodeInfosByViewId(name)){
            try{
                if(n.getWindowId()==root.getWindowId() && n.isVisibleToUser() &&
                        name.equals(n.getViewIdResourceName()) && pkg(root).equals(pkg(n)))found=true;
            }finally{n.recycle();}
        }
        return found;
    }
    boolean allowed(String pkg){
        if(!primary)return false;
        if(MEASURE.equals(pkg) || home!=null && home.getPackageName().equals(pkg))return true;
        int mask=getSharedPreferences("view",0).getInt("mask",0);
        for(int i=0;i<APPS.length;i++)if(pkg.equals(APPS[i]))return (mask & (1<<i))!=0;
        return false;
    }
    private boolean locked(){
        KeyguardManager k=getSystemService(KeyguardManager.class);
        return k.isKeyguardLocked() || k.isDeviceLocked();
    }
    private boolean call(){
        int mode=getSystemService(AudioManager.class).getMode();
        return getSystemService(TelecomManager.class).isInCall() ||
               mode==AudioManager.MODE_IN_CALL || mode==AudioManager.MODE_IN_COMMUNICATION ||
               mode==AudioManager.MODE_RINGTONE;
    }
    private boolean human(){
        return paused || held || (touch>0 && SystemClock.elapsedRealtime()-touch<5000);
    }
    Display display(){return getSystemService(WindowManager.class).getDefaultDisplay();}
    Point size(){Point p=new Point();display().getRealSize(p);return p;}
    private String pkg(AccessibilityNodeInfo n){return n==null?"":String.valueOf(n.getPackageName());}
    private boolean edge(AccessibilityWindowInfo w,Point panel,Rect r){
        w.getBoundsInScreen(r);
        return w.getType()==AccessibilityWindowInfo.TYPE_SYSTEM &&
               WindowScope.edge(panel.x,panel.y,r.left,r.top,r.right,r.bottom,w.isActive(),w.isFocused());
    }
    private ComponentName activity(AccessibilityNodeInfo root){
        ActivityWindow w=top;
        if(root==null)return null;
        ActivityWindow captured=w;
        if(w==null || !w.component.getPackageName().equals(pkg(root))){
            // A launcher returning from a system surface may only emit a
            // widget event. Require its actual workspace, never infer a
            // social Activity from the package or a previously seen title.
            if(home==null || !home.getPackageName().equals(pkg(root)) ||
                    !workspace(root,0,new int[]{180}))return null;
            w=new ActivityWindow(home,root.getWindowId(),true);
        }
        if(w.suspended){
            int active=-1,focused=-1,count=0;
            boolean blocked=false;
            Point panel=size();
            for(AccessibilityWindowInfo x:getWindows()){
                if(x.getType()==AccessibilityWindowInfo.TYPE_APPLICATION){
                    if(x.isActive()){active=x.getId();count++;}
                    if(x.isFocused())focused=x.getId();
                    if(x.getId()!=w.id)blocked=true;
                }else if(x.getType()==AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY){
                    if(x.isActive() || x.isFocused())blocked=true;
                }else if(!edge(x,panel,new Rect()))blocked=true;
            }
            if(!WindowScope.canRestore(w.id,root.getWindowId(),w.component.getPackageName(),
                                        pkg(root),active,focused,count,blocked) || captured!=top)return null;
        }
        return w.component;
    }
    private boolean commentList(AccessibilityNodeInfo n,String app,int id,WindowScope.CommentList shape,
                                int depth,int[] budget){
        if(depth>36 || --budget[0]<0 || n.isPassword() ||
                !WindowScope.sameOwner(id,n.getWindowId(),app,pkg(n)))return false;
        if(n.isVisibleToUser()){
            Rect r=new Rect();n.getBoundsInScreen(r);
            String cls=String.valueOf(n.getClassName());
            boolean editor=n.isEditable() || cls.endsWith("EditText");
            boolean list=n.isScrollable() || cls.endsWith("RecyclerView") || cls.endsWith("ListView");
            shape.add(editor?null:n.getText(),list,editor,n.isFocused(),r.left,r.top,r.right,r.bottom);
            if(!editor && n.getContentDescription()!=null)
                shape.add(n.getContentDescription(),false,false,false,r.left,r.top,r.right,r.bottom);
        }
        for(int i=0;i<n.getChildCount();i++){
            AccessibilityNodeInfo child=n.getChild(i);
            if(child==null)return false;
            try{if(!commentList(child,app,id,shape,depth+1,budget))return false;}
            finally{child.recycle();}
        }
        return true;
    }
    private void layer(JSONObject out,AccessibilityNodeInfo root,Point panel) throws Exception {
        long seq=change;
        ActivityWindow base=top,request=permission;
        Handoff prior=handoff;
        boolean orphan=base==null;
        if(orphan && prior!=null && prior.system==null && request==null && lastRequest==null)
            base=prior.source;
        long generation=requestGeneration;
        if(root==null || base==null || base.id<0 || base.id==root.getWindowId() || human())return;
        String owner=base.component.getPackageName();
        if(!allowed(owner) || !(APPS[0].equals(owner)||APPS[1].equals(owner)))return;
        boolean same=owner.equals(pkg(root));
        int front=root.getWindowId();
        if(!same && (request==null || !base.suspended ||
                !WindowScope.sameOwner(request.id,front,request.component.getPackageName(),pkg(root))))return;
        int lower=-1,upper=-1,active=-1,focused=-1,count=0;
        for(AccessibilityWindowInfo w:getWindows()){
            if(w.getType()==AccessibilityWindowInfo.TYPE_APPLICATION){
                count++;
                if(w.isActive()){if(active!=-1)return;active=w.getId();}
                if(w.isFocused()){if(focused!=-1)return;focused=w.getId();}
                if(w.getId()==front)upper=w.getLayer();
                else if(w.getId()==base.id){
                    AccessibilityNodeInfo under=w.getRoot();
                    if(under==null)return;
                    try{
                        if(!WindowScope.sameOwner(base.id,under.getWindowId(),owner,pkg(under)))return;
                    }finally{under.recycle();}
                    lower=w.getLayer();
                }
            }else if(w.getType()==AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY){
                if(w.isActive() || w.isFocused())return;
            }else if(!edge(w,panel,new Rect()))return;
        }
        boolean paired=WindowScope.pair(base.id,front,lower,upper,count,active,focused,false);
        if(seq!=change || permission!=request || human() || locked() || call())return;
        if(orphan){
            if(top!=null || prior==null || prior!=handoff || lastRequest!=null || !same)return;
            long now=SystemClock.elapsedRealtime();
            JSONObject proof=new JSONObject().put("app",owner)
                .put("activity",base.component.getClassName()).put("generation",seq)
                .put("base",base.id).put("front",front);
            if(!paired){
                if(upper<0 || lower>=0 || !prior.cover.matches(prior.captured,now,prior.touched,touch,
                        base.id,front,active,focused,count)){
                    out.put("sheet_gap","transition");return;
                }
                WindowScope.CommentList shape=new WindowScope.CommentList(panel.x,panel.y);
                if(!commentList(root,owner,front,shape,0,new int[]{520}) || !shape.valid()){
                    out.put("sheet_gap","structure");return;
                }
                proof.put("list_top",shape.top).put("list_bottom",Math.min(shape.bottom,shape.footer));
            }
            if(seq==change && top==null && prior==handoff && lastRequest==null && permission==null &&
                    WindowScope.sheet(prior.captured,SystemClock.elapsedRealtime(),prior.touched,
                                      touch,prior.system!=null,same,true))
                out.put("public_sheet",proof);
            return;
        }
        if(!paired || top!=base)return;
        if(same)out.put("app_layer",true);
        else out.put("permission_window",new JSONObject().put("app",owner)
                .put("base",base.id).put("front",front).put("generation",generation)
                .put("activity",base.component.getClassName()));
    }
    private void systemState(JSONObject out,AccessibilityNodeInfo root,Point panel,String name,ComponentName c)
            throws Exception {
        if(!primary || human())return;
        long seq=change,now=SystemClock.elapsedRealtime();
        if(APPS[0].equals(name) || APPS[1].equals(name)){
            ActivityWindow w=top;
            if(w!=null && c!=null && c.equals(w.component) && root!=null && root.getWindowId()>=0 &&
                    (w.id<0 || w.id==root.getWindowId()) && !out.has("app_layer") && seq==change){
                handoff=new Handoff(new ActivityWindow(c,root.getWindowId(),false),now,touch);
                out.put("public_window",root.getWindowId());
            }
            return;
        }
        Handoff h=handoff;
        if(!name.isEmpty() || h==null || h.system==null || root==null || out.has("permission_window"))return;
        String owner=h.source.component.getPackageName();
        int front=h.system.id>=0?h.system.id:root.getWindowId(),base=h.source.id;
        if(!allowed(owner) || !WindowScope.sameOwner(front,root.getWindowId(),
                h.system.component.getPackageName(),pkg(root)))return;
        String kind=h.kind;
        if("widget".equals(kind) || h.system.id<0){
            if("settings".equals(kind) || !hasControl(root,"permission_deny_button") ||
                    !(hasControl(root,"permission_allow_button") ||
                      hasControl(root,"permission_allow_foreground_only_button") ||
                      hasControl(root,"permission_allow_one_time_button")))return;
            kind="request";
        }
        int active=-1,focus=-1,apps=0,upper=-1,lower=-1;
        for(AccessibilityWindowInfo w:getWindows()){
            if(w.getType()==AccessibilityWindowInfo.TYPE_APPLICATION){
                apps++;
                if(w.isActive()){if(active!=-1)return;active=w.getId();}
                if(w.isFocused()){if(focus!=-1)return;focus=w.getId();}
                if(w.getId()==front)upper=w.getLayer();
                else if(w.getId()==base){
                    AccessibilityNodeInfo n=w.getRoot();
                    if(n==null)return;
                    try{if(!WindowScope.sameOwner(base,n.getWindowId(),owner,pkg(n)))return;}
                    finally{n.recycle();}
                    lower=w.getLayer();
                }else return;
            }else if(w.getType()==AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY){
                if(w.isActive() || w.isFocused())return;
            }else if(!edge(w,panel,new Rect()))return;
        }
        if(upper<0 || !WindowScope.transition(h.captured,h.opened,now,h.touched,touch,base,front,
                active,focus,apps,false,lower>=0 && upper>lower) || h!=handoff ||
                seq!=change || human() || locked() || call())return;
        out.put("system_handoff",new JSONObject().put("app",owner).put("activity",h.source.component.getClassName())
                .put("base",base).put("front",front).put("generation",h.generation).put("kind",kind));
    }
    private boolean choices(AccessibilityNodeInfo n,RequestChoice result,String pkg,int id,
                            int depth,int[] budget){
        if(depth>14 || --budget[0]<0 || n.isPassword() || !WindowScope.sameOwner(id,n.getWindowId(),pkg,pkg(n)))return false;
        if(n.isVisibleToUser()){
            Rect r=new Rect();
            n.getBoundsInScreen(r);
            boolean button=n.isClickable() && n.isEnabled() && !n.isCheckable() &&
                    !n.isEditable() && n.getChildCount()==0;
            result.add(n.getText()==null?"":n.getText().toString(),
                       n.getContentDescription()==null?"":n.getContentDescription().toString(),
                       n.getViewIdResourceName(),button,n.isChecked(),r.left,r.top,r.right,r.bottom);
        }
        for(int i=0;i<n.getChildCount();i++){
            AccessibilityNodeInfo child=n.getChild(i);
            if(child==null)return false;
            try{if(!choices(child,result,pkg,id,depth+1,budget))return false;}
            finally{child.recycle();}
        }
        return true;
    }
    private void negativeChoice(JSONObject out,AccessibilityNodeInfo root,Point panel) throws Exception{
        JSONObject w=out.optJSONObject("system_handoff");
        if(w==null)w=out.optJSONObject("permission_window");
        if(w==null || !"request".equals(w.optString("kind","request")) || root==null ||
                w.getInt("front")!=root.getWindowId())return;
        long seq=change;
        PackageManager pm=getPackageManager();
        String owner=w.getString("app");
        try{
            RequestChoice result=new RequestChoice(pm.getApplicationLabel(pm.getApplicationInfo(owner,0)).toString());
            if(!choices(root,result,pkg(root),root.getWindowId(),0,new int[]{144})){
                out.put("choice_status","unavailable");return;
            }
            out.put("choice_status",result.reason(panel.x,panel.y));
            int[] bounds=result.plain(panel.x,panel.y);
            if(bounds==null || seq!=change || human() || locked() || call())return;
            out.put("plain_negative",new JSONObject().put("front",w.getInt("front"))
                    .put("generation",w.getLong("generation")).put("group","camera")
                    .put("bounds",new org.json.JSONArray(bounds)));
            lastRequest=new RequestSample(w,SystemClock.elapsedRealtime(),touch);
        }catch(PackageManager.NameNotFoundException ignored){}
    }
    private boolean collectNotice(AccessibilityNodeInfo n,RequestChoice.Notice notice,String app,int id,
                                  int depth,int[] budget){
        if(depth>24 || --budget[0]<0 || n.isPassword() ||
                !WindowScope.sameOwner(id,n.getWindowId(),app,pkg(n)))return false;
        if(n.isVisibleToUser()){
            notice.add(n.getText(),n.isEditable());
            notice.add(n.getContentDescription(),n.isEditable());
        }
        for(int i=0;i<n.getChildCount();i++){
            AccessibilityNodeInfo child=n.getChild(i);
            if(child==null)return false;
            try{if(!collectNotice(child,notice,app,id,depth+1,budget))return false;}
            finally{child.recycle();}
        }
        return true;
    }
    // A missing Activity after denial must never make the screen generally
    // readable. Report only a local notice bound to the actual prior request.
    private void returnedNotice(JSONObject out,AccessibilityNodeInfo node,Point panel) throws Exception {
        RequestSample sample=lastRequest;
        if(sample==null || node==null || out.has("system_handoff") || out.has("permission_window") ||
                out.has("app_layer") || out.has("viewer_layer") || human())return;
        long now=SystemClock.elapsedRealtime(),seq=change;
        JSONObject source=sample.window;
        String owner=source.getString("app");
        int id=node.getWindowId(),front=source.getInt("front");
        if(now-sample.observed>90000 || sample.touched!=touch ||
                (sample.returned>=0 && id!=sample.returned)){lastRequest=null;return;}
        if(!allowed(owner) || !(APPS[0].equals(owner)||APPS[1].equals(owner)) ||
                !owner.equals(pkg(node)) || id<0 || id==front ||
                getPackageManager().checkPermission(android.Manifest.permission.CAMERA,owner)!=PackageManager.PERMISSION_DENIED)return;
        int active=-1,focused=-1,apps=0;
        for(AccessibilityWindowInfo w:getWindows()){
            if(w.getType()==AccessibilityWindowInfo.TYPE_APPLICATION){
                apps++;
                if(w.isActive())active=w.getId();
                if(w.isFocused())focused=w.getId();
            }else if(w.getType()==AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY){
                if(w.isActive() || w.isFocused())return;
            }else if(!edge(w,panel,new Rect()))return;
        }
        if(!WindowScope.afterRequest(sample.observed,now,sample.touched,touch,front,id,active,focused,apps,false))return;
        sample.returned=id;
        RequestChoice.Notice notice=new RequestChoice.Notice();
        boolean matches=collectNotice(node,notice,owner,id,0,new int[]{256}) && notice.supported();
        if(sample!=lastRequest || seq!=change || human() || locked() || call())return;
        if(!matches){
            // Ordinary app navigation is not a reason to keep walking a tree.
            if(!out.optString("activity").isEmpty() || notice.editable)lastRequest=null;
            return;
        }
        out.put("request_return",new JSONObject().put("source",source).put("current",id)
                .put("change",seq).put("notice","camera_disabled"));
    }
    private boolean workspace(AccessibilityNodeInfo n,int depth,int[] budget){
        if(depth>12 || --budget[0]<0 || n.isPassword() || !home.getPackageName().equals(pkg(n)))return false;
        String id=String.valueOf(n.getViewIdResourceName());
        if(n.isVisibleToUser() && id.matches(".*:id/(workspace|workspace_indicator|page_indicator|workspace_page_indicator)"))
            return true;
        for(int i=0;i<n.getChildCount() && budget[0]>0;i++){
            AccessibilityNodeInfo child=n.getChild(i);
            if(child!=null){
                try{if(workspace(child,depth+1,budget))return true;}finally{child.recycle();}
            }
        }
        return false;
    }
    JSONObject state() throws Exception {
        boolean lock=locked(),awake=getSystemService(PowerManager.class).isInteractive(),busy=call();
        Point d=size();
        JSONObject j=new JSONObject().put("awake",awake).put("locked",lock).put("call",busy)
            .put("human",human()).put("touch",touch).put("width",d.x).put("height",d.y).put("primary",primary)
            .put("rotation",display().getRotation()).put("mask",getSharedPreferences("view",0).getInt("mask",0));
        String ime=Settings.Secure.getString(getContentResolver(),Settings.Secure.DEFAULT_INPUT_METHOD);
        ComponentName decoder=new ComponentName("org.phoneflow.hid","org.phoneflow.hid.PhysicalInput");
        j.put("decoder",ime!=null && decoder.equals(ComponentName.unflattenFromString(ime)));
        int inset=0;
        String name="",cls="";
        if(awake && !lock && !busy){
            for(AccessibilityWindowInfo w:getWindows()){
                if(w.getType()==AccessibilityWindowInfo.TYPE_INPUT_METHOD){
                    Rect r=new Rect();w.getBoundsInScreen(r);inset=r.top>0?r.top:-1;
                }
            }
            AccessibilityNodeInfo node=getRootInActiveWindow();
            String app=pkg(node);ComponentName c=activity(node);
            if(allowed(app) && c!=null && c.getPackageName().equals(app)){
                name=app;cls=c.getClassName();
            }
            try{
                if(primary && inset==0)layer(j,node,d);
                if(inset==0 || !name.isEmpty())systemState(j,node,d,name,c);
                if(primary && inset==0 && name.isEmpty() && !human())negativeChoice(j,node,d);
                if(primary && inset==0 && lastRequest!=null)returnedNotice(j,node,d);
                // A reason code is not ownership evidence. Never include an
                // unshared package, screen text or a control from Android.
                ActivityWindow prior=top;
                if(primary && inset==0 && name.isEmpty() && !human() &&
                        !j.has("permission_window") && !j.has("system_handoff")){
                    j.put("focus_gap",node==null?"no_root":handoff!=null && handoff.system!=null?"system_geometry":
                          prior==null?"missing_source":controller==null?"no_handler":
                          permission!=null?"window_pair":controller.getPackageName().equals(app)?
                          "unverified_handler":"unverified_foreground");
                }
            }
            catch(RuntimeException ignored){} // unavailable evidence never authorizes an action
            finally{if(node!=null)node.recycle();}
        }
        Exercise trial=exercise;
        if(trial!=null && !busy && awake && !lock && !human())trial.summary(j,name);
        return j.put("pointer_meter",true).put("dialog_scope",1).put("observer_revision",7).put("handoff_scope",1)
                .put("request_return_scope",1).put("comment_list_scope",1)
                .put("package",name).put("activity",cls).put("ime_top",inset)
                .put("home",home==null?"":home.flattenToString());
    }
    JSONObject lockStatus() throws Exception {
        if(!primary || !locked() || human() || call())throw new IOException();
        AccessibilityNodeInfo root=getRootInActiveWindow();
        if(!"com.android.systemui".equals(pkg(root)))throw new IOException();
        try{
            org.json.JSONArray ids=new org.json.JSONArray();
            JSONObject status=new JSONObject().put("ids",ids);
            lockNode(root,status,ids,0,new int[]{480});
            if(!locked()||human()||call()||ids.length()==0)throw new IOException();
            return status;
        }finally{root.recycle();}
    }
    private void lockNode(AccessibilityNodeInfo n,JSONObject status,org.json.JSONArray ids,
                          int depth,int[] budget) throws Exception {
        if(--budget[0]<0 || depth>36)throw new IOException();
        if(!"com.android.systemui".equals(pkg(n)))return;
        String id=String.valueOf(n.getViewIdResourceName()).replaceFirst("^com.android.systemui:id/","");
        if(id.matches("(?i).*(sim|puk|emergency_button_in_call).*"))throw new IOException();
        if(n.isVisibleToUser()){
            if(id.matches("pinEntry|pin_entry|keyguard_pin_entry")){
                if(status.has("entry") || !n.isPassword() || !n.isEnabled() || !n.isFocused())throw new IOException();
                int start=n.getTextSelectionStart(),end=n.getTextSelectionEnd();
                if(start<0 || start!=end || n.getText()==null || n.getText().length()!=start)throw new IOException();
                status.put("entry",start==0?"empty":"filled");ids.put(id);
            }else if(n.isPassword())throw new IOException();
            else if(id.matches("keyguard_root_view|keyguard_status_view|keyguard_bottom_area|keyguard_pin_view"))ids.put(id);
        }
        for(int k=0;k<n.getChildCount();k++){
            AccessibilityNodeInfo child=n.getChild(k);
            if(child==null)continue;
            try{lockNode(child,status,ids,depth+1,budget);}finally{child.recycle();}
        }
    }
    private AccessibilityNodeInfo checked(String app) throws Exception {
        if(live!=this || Share.live==null || human() || locked() || call() ||
            !getSystemService(PowerManager.class).isInteractive() || !allowed(app))throw new IOException();
        AccessibilityNodeInfo n=getRootInActiveWindow();
        ComponentName c=activity(n);
        if(c==null || !app.equals(c.getPackageName()) ||
           c.getClassName().matches("(?i).*(password|login|payactivity|wallet|authactivity).*") ||
           !app.equals(pkg(n))){
            if(n!=null)n.recycle();
            throw new IOException();
        }
        return n;
    }
    private java.util.Set<Rect> imageScope(String app,ViewerFrames frames) throws Exception {
        frames.at(ViewerFrames.Stage.WINDOWS);
        if(MEASURE.equals(app)||home!=null&&home.getPackageName().equals(app))throw new IOException();
        java.util.Set<Rect> masked=new java.util.HashSet<>();
        Point panel=size();
        int active=0;
        for(AccessibilityWindowInfo w:getWindows()){
            int type=w.getType();
            if(type==AccessibilityWindowInfo.TYPE_APPLICATION){
                AccessibilityNodeInfo root=w.getRoot();
                if(root==null)throw frames.blocked(ViewerFrames.Stage.NO_ROOT);
                try{
                    if(!app.equals(pkg(root)))throw frames.blocked(ViewerFrames.Stage.FOREIGN);
                    AccessibilityNodeInfo input=root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                    if(input!=null){
                        try{if(input.isPassword())throw frames.blocked(ViewerFrames.Stage.PASSWORD);}
                        finally{input.recycle();}
                    }
                }finally{root.recycle();}
                if(w.isActive())active++;
            }else if(type!=AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY){
                Rect r=new Rect();
                if(!edge(w,panel,r))throw frames.blocked(ViewerFrames.Stage.MASK);
                masked.add(r);
            }
        }
        if(active!=1)throw frames.blocked(ViewerFrames.Stage.ACTIVE);
        return masked;
    }
    private JSONObject sheetState(String app,Share session) throws Exception {
        if(live!=this || session!=Share.live || !session.sharing() || !allowed(app) ||
                !(APPS[0].equals(app)||APPS[1].equals(app)))throw new IOException();
        JSONObject status=state(),proof=status.getJSONObject("public_sheet");
        if(!app.equals(proof.getString("app")) || !"missing_source".equals(status.optString("focus_gap")) ||
                status.has("system_handoff") || status.has("permission_window") ||
                status.has("request_return") || status.has("viewer_layer") ||
                status.getInt("ime_top")!=0 || status.getInt("rotation")!=0 ||
                proof.getString("activity").matches("(?i).*(password|login|payactivity|wallet|authactivity|camera).*"))
            throw new IOException();
        return proof;
    }
    // Do not manufacture an Activity, enable general TREE/PNG or grant HID
    // focus when Android has stopped announcing the foreground.
    byte[] sheetFrame(String app,Share session) throws Exception {
        ViewerFrames frames=session.frames;
        frames.at(ViewerFrames.Stage.SHEET);
        JSONObject before=sheetState(app,session);
        java.util.Set<Rect> masked=imageScope(app,frames);
        java.util.Set<Rect> cover=new java.util.HashSet<>(masked);
        Point display=size();
        if(before.has("list_top")){
            cover.add(new Rect(0,0,display.x,before.getInt("list_top")));
            cover.add(new Rect(0,before.getInt("list_bottom"),display.x,display.y));
        }
        ViewerFrames.Verify check=()->verifySheet(app,session,masked,before,display);
        byte[] data=frames.pixels(()->session.frame(display,cover),check);
        check.check();
        return data;
    }
    private void verifySheet(String app,Share session,java.util.Set<Rect> masked,JSONObject before,Point display) throws Exception {
        ViewerFrames frames=session.frames;
        if(!masked.equals(imageScope(app,frames)) || !display.equals(size()))
            throw frames.blocked(ViewerFrames.Stage.END_MASK);
        frames.at(ViewerFrames.Stage.END_SHEET);
        JSONObject after=sheetState(app,session);
        if(before.getLong("generation")!=after.getLong("generation") ||
                before.optInt("list_top",-1)!=after.optInt("list_top",-1) ||
                before.optInt("list_bottom",-1)!=after.optInt("list_bottom",-1) ||
                before.getInt("base")!=after.getInt("base") || before.getInt("front")!=after.getInt("front") ||
                !before.getString("activity").equals(after.getString("activity")))throw new IOException();
    }
    private void verifyFrame(String app,Share session,java.util.Set<Rect> masked,Point display,long seq,int id)
            throws Exception {
        ViewerFrames frames=session.frames;
        if(!masked.equals(imageScope(app,frames)) || !display.equals(size()))
            throw frames.blocked(ViewerFrames.Stage.END_MASK);
        frames.at(ViewerFrames.Stage.END_FOCUS);
        AccessibilityNodeInfo end=checked(app);
        try{
            if(session!=Share.live || !session.sharing())throw frames.blocked(ViewerFrames.Stage.PROJECTION);
            if(id!=end.getWindowId())throw frames.blocked(ViewerFrames.Stage.WINDOW_ID);
            if(seq!=change)throw frames.blocked(ViewerFrames.Stage.CHANGE);
        }finally{end.recycle();}
    }
    byte[] read(String app,boolean image,Share session) throws Exception {
        if(image)session.frames.at(ViewerFrames.Stage.FOCUS);
        long seq=change;
        AccessibilityNodeInfo root=checked(app);
        int id=root.getWindowId();
        byte[] data;
        try{
            if(image){
                ViewerFrames frames=session.frames;
                java.util.Set<Rect> masked=imageScope(app,frames);
                Point display=size();
                ViewerFrames.Verify check=()->verifyFrame(app,session,masked,display,seq,id);
                data=frames.pixels(()->session.frame(display,masked),check);
                check.check();
                return data;
            }else{
                ByteArrayOutputStream buf=new ByteArrayOutputStream();
                XmlSerializer x=Xml.newSerializer();x.setOutput(buf,"UTF-8");
                x.startTag(null,"hierarchy").attribute(null,"rotation",""+display().getRotation());
                writeNode(x,root,app,home!=null&&app.equals(home.getPackageName()),0,new int[]{2400},buf);
                x.endTag(null,"hierarchy");x.flush();data=buf.toByteArray();
            }
        }finally{root.recycle();}
        AccessibilityNodeInfo end=checked(app);
        try{if(seq!=change || id!=end.getWindowId() || Share.live!=session)throw new IOException();}
        finally{end.recycle();}
        return data;
    }
    private String label(CharSequence s,boolean desktop){
        if(s==null)return "";
        String v=s.toString();
        if(desktop && !v.matches("(?:小红书|抖音|微信|(?:第\\s*|Page\\s*)?\\d{1,2}\\s*(?:页[，,]?\\s*共|/|of)\\s*\\d{1,2}\\s*页?)"))return "";
        return v.length()>4096?v.substring(0,4096):v;
    }
    private void writeNode(XmlSerializer x,AccessibilityNodeInfo n,String app,boolean desktop,int depth,
                           int[] budget,ByteArrayOutputStream buf) throws Exception {
        if(--budget[0]<0 || depth>64 || buf.size()>3000000 || n.isPassword())throw new IOException();
        if(!app.equals(pkg(n)))return;
        Rect r=new Rect();n.getBoundsInScreen(r);
        x.startTag(null,"node").attribute(null,"package",app).attribute(null,"class",String.valueOf(n.getClassName()))
          .attribute(null,"resource-id",label(n.getViewIdResourceName(),false))
          .attribute(null,"text",label(n.getText(),desktop)).attribute(null,"content-desc",label(n.getContentDescription(),desktop))
          .attribute(null,"hint",label(n.getHintText(),desktop)).attribute(null,"showing-hint-text",""+n.isShowingHintText())
          .attribute(null,"visible-to-user",""+n.isVisibleToUser()).attribute(null,"enabled",""+n.isEnabled())
          .attribute(null,"checked",""+n.isChecked()).attribute(null,"clickable",""+n.isClickable())
          .attribute(null,"focusable",""+n.isFocusable()).attribute(null,"focused",""+n.isFocused())
          .attribute(null,"password","false").attribute(null,"scrollable",""+n.isScrollable())
          .attribute(null,"selected",""+n.isSelected()).attribute(null,"long-clickable",""+n.isLongClickable())
          .attribute(null,"bounds",r.toShortString());
        int count=n.getChildCount();
        if(count>2400)throw new IOException();
        for(int k=0;k<count;k++){
            AccessibilityNodeInfo child=n.getChild(k);
            if(child==null)continue;
            try{writeNode(x,child,app,desktop,depth+1,budget,buf);}finally{child.recycle();}
        }
        x.endTag(null,"node");
    }
}
