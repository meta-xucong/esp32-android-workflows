package org.phoneflow.cast;

/** Geometry of system regions that can be completely masked before transmission. */
final class WindowScope {
    private WindowScope() {}
    static boolean fresh(long sample,long now) {
        return sample>=0 && sample<=now && now-sample<=800;
    }
    // Read-only evidence. The caller must independently prove the lower
    // window is still present and the only upper window has the same owner.
    static boolean sheet(long captured,long now,long touch,long current,boolean system,
                         boolean sameOwner,boolean paired){
        return !system && sameOwner && paired && captured>0 && now>=captured &&
               now-captured<=90000 && touch==current;
    }
    // A full-screen dialog can remove its parent from the list of accessible
    // windows. Link those events immediately, not when a client reconnects.
    static final class Cover {
        private int front=-1;
        private long departed=-1,arrived=-1;
        private boolean expired;
        synchronized void removed(int base,int id,long now){
            if(id<0)return;
            if(id==front)expired=true;
            if(id==base && departed<0)departed=now;
        }
        synchronized void appeared(int base,int id,long now){
            if(id<0 || id==base)return;
            if(front>=0 && front!=id)expired=true;
            if(front<0){front=id;arrived=now;}
        }
        synchronized boolean matches(long captured,long now,long originalTouch,long touch,
                                     int base,int root,int active,int focused,int count){
            return !expired && departed>=captured && departed<=now && departed-captured<=3500 &&
                count==1 && root==front &&
                transition(captured,arrived,now,originalTouch,touch,base,root,active,focused,count,false,false);
        }
    }
    // Only a bounded list below a comment count can be exposed. Never
    // retain labels, transfer the underlying video, or expose the composer.
    static final class CommentList {
        final int width,height;
        int header=-1,top=-1,bottom=-1,footer;
        boolean unsafe;
        CommentList(int w,int h){width=w;height=h;footer=h;}
        void add(CharSequence label,boolean list,boolean editor,boolean focused,
                 int l,int t,int r,int b){
            if(editor){
                if(focused || t<=0)unsafe=true;
                footer=Math.min(footer,t);
                return;
            }
            if(l<0 || r>width || t<0 || b>height || l>=r || t>=b)return;
            if(list && r-l>=width*2/3 && b-t>=height/7){
                if(top>=0 && (t!=top || b!=bottom))unsafe=true;
                top=t;bottom=b;
            }
            if(label==null || label.length()>32 || b-t>height/8)return;
            String text=label.toString().replaceAll("[\\s\\u00a0\\u3000]","");
            if(text.matches("(?i)(?:共?[0-9,.]+[万亿wk]?条?评论|评论[0-9,.]+[万亿wk]?|[0-9,.]+[km]?comments?)")){
                if(header>=0 && header!=b)unsafe=true;
                header=b;
            }
        }
        boolean valid(){
            return !unsafe && header>0 && top>=header-height/30 && top<=header+height/10 &&
                top>=height/10 && bottom>top && Math.min(footer,bottom)-top>=height/7;
        }
    }
    static boolean edge(int width,int height,int left,int top,int right,int bottom,
                        boolean active,boolean focused) {
        if(active || focused || left<0 || top<0 || right>width || bottom>height ||
           left>=right || top>=bottom)return false;
        int w=right-left,h=bottom-top;
        if((top==0 || bottom==height) && h<=height/12)return true;
        // Gesture navigation can expose two tall, narrow system windows.
        return (left==0 || right==width) && w<=width/14 && top<=height/12 &&
               bottom>=height-height/12;
    }
    static boolean sameOwner(int original,int current,String app,String root) {
        return original>=0 && original==current && app!=null && app.equals(root);
    }
    // Accessibility may report a widget after its owning Activity. This
    // cannot establish a request. Only retain a previously proven component
    // on the very same platform window. Unknown activities invalidate it.
    static boolean retainRequest(int original,int current,String handler,String pkg,String cls) {
        return sameOwner(original,current,handler,pkg) && cls!=null &&
               (cls.startsWith("android.widget.") || cls.startsWith("android.view.") ||
                cls.equals("android.app.Dialog") || cls.equals("android.app.AlertDialog"));
    }
    // An application retained behind a separate, focused application window.
    // Extra windows, a missing base or split focus invalidate the evidence.
    static boolean pair(int base,int front,int baseLayer,int frontLayer,int apps,
                        int active,int focused,boolean obstructed) {
        return !obstructed && base>=0 && front>=0 && base!=front && apps==2 &&
               baseLayer>=0 && frontLayer>baseLayer && active==front && focused==front;
    }
    // A permission controller can replace the calling activity. Never infer
    // ownership from missing windows, package names alone or a screen title.
    static boolean transition(long captured,long opened,long now,long touch,long current,
                              int base,int front,int active,int focused,int apps,
                              boolean obstructed,boolean underVerified) {
        return captured>0 && opened>=captured && opened-captured<=3500 &&
               now>=opened && now-opened<=90000 && touch==current && !obstructed &&
               base>=0 && front>=0 && base!=front && active==front && focused==front &&
               (apps==1 || (apps==2 && underVerified));
    }
    static boolean afterRequest(long sample,long now,long touched,long current,int front,
                                int rootId,int active,int focused,int apps,boolean blocked){
        return sample>0 && now>=sample && now-sample<=90000 && touched==current &&
               front>=0 && rootId>=0 && rootId!=front && apps==1 &&
               rootId==active && rootId==focused && !blocked;
    }
    static boolean canRestore(int activityId,int rootId,String app,String root,
                              int activeId,int focusedId,int activeApps,boolean obstructed) {
        return !obstructed && activeApps==1 && activeId==rootId && focusedId==rootId &&
               sameOwner(activityId,rootId,app,root);
    }
}
