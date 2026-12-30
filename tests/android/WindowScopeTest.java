package org.phoneflow.cast;

/** No Android runtime or handset needed. Run each group with assertions enabled. */
public final class WindowScopeTest {
    private static WindowScope.Cover cover(boolean reversed){
        WindowScope.Cover c=new WindowScope.Cover();
        if(reversed)c.appeared(15,27,1040);
        c.removed(15,15,1050);
        if(!reversed)c.appeared(15,27,1055);
        return c;
    }
    private static WindowScope.CommentList list(String title,int w,int h){
        WindowScope.CommentList l=new WindowScope.CommentList(w,h);
        l.add(title,false,false,true,10,h/3,w/2,2*h/5);
        l.add(null,true,false,false,0,2*h/5,w,h*19/20);
        l.add(null,false,true,false,10,h*9/10,w-10,h);
        return l;
    }
    static RequestChoice prompt(String negative){
        RequestChoice r=new RequestChoice("测试应用");
        r.add("要允许测试应用使用相机吗？","","",false,false,70,390,980,500);
        r.add("允许","","",true,false,50,650,1020,800);
        r.add(negative,"","",true,false,50,800,1020,950);
        r.add("禁止且不再询问","","",true,false,50,950,1020,1100);
        return r;
    }
    static boolean edge(int l,int t,int r,int b){
        return WindowScope.edge(1080,2400,l,t,r,b,false,false);
    }
    public static void main(String[] args) {
        if(!WindowScopeTest.class.desiredAssertionStatus())throw new AssertionError("use -ea");
        switch(args[0]){
            case "Product":
                assert cover(false).matches(1000,20000,66,66,15,27,27,27,1);
                WindowScope.CommentList visible=list("共 10 条评论",1080,2400);
                assert visible.valid() && visible.top==960 && visible.footer==2160;
                assert WindowScope.sheet(5,25,8,8,false,true,true);
                RequestChoice.Notice notice=new RequestChoice.Notice();
                notice.add("还没有为这个应用开启相机权限",false);
                assert notice.supported();
                assert WindowScope.afterRequest(2,3,4,4,7,11,11,11,1,false);
                assert prompt("禁止").plain(1080,2400)[1]==800;
                assert WindowScope.transition(5,30,32,4,4,7,8,8,8,1,false,false);
                assert WindowScope.retainRequest(7,7,"handler","handler","android.app.Dialog");
                assert WindowScope.pair(3,10,1,2,2,10,10,false);
                assert WindowScope.fresh(101,102);
                assert edge(0,87,72,2358);
                assert edge(1008,87,1080,2358);
                assert edge(0,0,1080,112);
                assert edge(0,2358,1080,2400);
                assert WindowScope.sameOwner(41,41,"example.app","example.app");
                assert WindowScope.canRestore(41,41,"example.app","example.app",41,41,1,false);
                break;
            case "Compatibility":
                assert cover(true).matches(1000,31000,0,0,15,27,27,27,1);
                assert list("评论1.2万",720,1280).valid();
                assert list("121 comments",1440,3200).valid();
                assert list("共 10 条评论",1080,2400).valid();
                assert WindowScope.sheet(5,90005,0,0,false,true,true);
                assert !WindowScope.sheet(5,90006,0,0,false,true,true);
                RequestChoice.Notice parts=new RequestChoice.Notice();
                parts.add("Camera access",false);
                parts.add("Open settings",false);
                assert parts.supported();
                assert WindowScope.afterRequest(40,90040,5,5,13,8,8,8,1,false);
                assert prompt("拒绝").plain(1080,2400)[3]==950;
                assert prompt("Don't allow").plain(1080,2400)[3]==950;
                assert WindowScope.transition(5,3505,93505,0,0,94,6,6,6,2,false,true);
                assert WindowScope.retainRequest(7,7,"handler","handler","android.widget.LinearLayout");
                assert WindowScope.retainRequest(7,7,"handler","handler","android.view.View");
                assert WindowScope.pair(94,6,0,9,2,6,6,false);
                assert !WindowScope.pair(94,6,-1,9,2,6,6,false);
                assert !WindowScope.pair(94,6,0,9,1,6,6,false);
                assert !WindowScope.pair(94,6,0,9,3,6,6,false);
                assert WindowScope.fresh(1000,1800);
                assert WindowScope.edge(720,1600,0,60,48,1570,false,false);
                assert WindowScope.edge(2400,1080,0,0,2400,76,false,false);
                assert !edge(0,0,0,2400);
                assert !edge(0,0,1080,201);
                assert !edge(-1,87,72,2358);
                assert !edge(1009,88,1081,2358);
                assert !WindowScope.sameOwner(-1,-1,"example.app","example.app");
                assert !WindowScope.canRestore(41,41,"a","a",-1,41,0,false);
                assert !WindowScope.canRestore(41,41,"a","a",41,-1,1,false);
                assert !WindowScope.canRestore(41,41,"a","a",41,41,2,false);
                break;
            case "Counterexamples":
                WindowScope.Cover c=cover(false);
                assert !c.matches(1000,2500,0,5,15,27,27,27,1);
                assert !c.matches(1000,2500,0,0,15,27,27,29,1);
                assert !c.matches(1000,2500,0,0,15,27,27,27,2);
                assert !c.matches(1000,92000,0,0,15,27,27,27,1);
                assert !c.matches(1000,2500,0,0,15,31,31,31,1);
                c.removed(15,27,2050);
                assert !c.matches(1000,2500,0,0,15,27,27,27,1);
                c=cover(false);
                c.appeared(15,33,1200);
                assert !c.matches(1000,2500,0,0,15,27,27,27,1);
                c=new WindowScope.Cover();
                c.appeared(15,27,1060);
                assert !c.matches(1000,2700,0,0,15,27,27,27,1);
                c.removed(15,15,4501);
                assert !c.matches(1000,6000,0,0,15,27,27,27,1);
                assert !list("订单 10 条评论",1080,2400).valid();
                assert !list("10条私信",1080,2400).valid();
                WindowScope.CommentList bad=list("共 10 条评论",1080,2400);
                bad.add(null,false,true,true,10,2250,990,2399);
                assert !bad.valid();
                bad=list("共 10 条评论",1080,2400);
                bad.add(null,true,false,false,0,500,1080,1200);
                assert !bad.valid();
                bad=new WindowScope.CommentList(1080,2400);
                bad.add("共 10 条评论",false,false,true,15,813,358,945);
                assert !bad.valid();
                bad.add(null,true,false,false,0,945,1080,2256);
                assert bad.valid();
                assert !WindowScope.sheet(5,8,8,9,false,true,true);
                assert !WindowScope.sheet(5,8,8,8,true,true,true);
                assert !WindowScope.sheet(5,8,8,8,false,false,true);
                assert !WindowScope.sheet(5,8,8,8,false,true,false);
                assert !WindowScope.sheet(8,5,8,8,false,true,true);
                RequestChoice.Notice editor=new RequestChoice.Notice();
                editor.add("相机开启教程",false);
                editor.add("授予定位权限",false);
                assert !editor.supported();
                editor.add("如何开启相机权限",true);
                assert !editor.supported();
                assert !WindowScope.afterRequest(40,90041,5,5,13,8,8,8,1,false);
                assert !WindowScope.afterRequest(40,50,5,6,13,8,8,8,1,false);
                assert !WindowScope.afterRequest(40,50,5,5,13,13,13,13,1,false);
                assert !WindowScope.afterRequest(40,50,5,5,13,8,7,8,1,false);
                assert !WindowScope.afterRequest(40,50,5,5,13,8,8,7,1,false);
                assert !WindowScope.afterRequest(40,50,5,5,13,8,8,8,2,false);
                assert !WindowScope.afterRequest(40,50,5,5,13,8,8,8,1,true);
                for(String n:new String[]{"不再询问","禁止且不再询问","禁止并记住","禁止 授权","同意",""})
                    assert prompt(n).plain(1080,2400)==null;
                RequestChoice twin=prompt("禁止");
                twin.add("禁止","","",true,false,40,1700,1020,1900);
                assert twin.plain(1080,2400)==null;
                RequestChoice box=prompt("不允许");
                box.add("下次不再询问","","",false,true,40,1700,1020,1900);
                assert box.plain(1080,2400)==null;
                RequestChoice overlap=prompt("禁止");
                overlap.add("始终允许","","",true,false,40,900,1020,1150);
                assert overlap.plain(1080,2400)==null;
                RequestChoice other=prompt("禁止");
                other.add("还有麦克风","","",false,false,40,300,980,500);
                assert other.plain(1080,2400)==null;
                assert !WindowScope.transition(5,3506,4000,0,0,7,8,8,8,1,false,false);
                assert !WindowScope.transition(5,6,90007,0,0,7,8,8,8,1,false,false);
                assert !WindowScope.transition(5,6,10,0,1,7,8,8,8,1,false,false);
                assert !WindowScope.transition(5,6,10,0,0,7,8,7,8,1,false,false);
                assert !WindowScope.transition(5,6,10,0,0,7,8,8,7,1,false,false);
                assert !WindowScope.transition(5,6,10,0,0,7,8,8,8,2,false,false);
                assert !WindowScope.transition(5,6,10,0,0,7,8,8,8,3,false,true);
                assert !WindowScope.transition(5,6,10,0,0,7,8,8,8,1,true,false);
                assert !WindowScope.retainRequest(-1,-1,"h","h","android.view.View");
                assert !WindowScope.retainRequest(7,8,"h","h","android.app.Dialog");
                assert !WindowScope.retainRequest(7,7,"h","other","android.app.Dialog");
                assert !WindowScope.retainRequest(7,7,"h","h","h.SettingsActivity");
                assert !WindowScope.retainRequest(7,7,"h","h",null);
                assert !WindowScope.pair(3,10,1,2,2,10,10,true);
                assert !WindowScope.pair(3,10,2,1,2,10,10,false);
                assert !WindowScope.pair(3,10,1,2,2,10,3,false);
                assert !WindowScope.pair(3,10,1,2,2,3,10,false);
                assert !WindowScope.pair(3,3,1,2,2,3,3,false);
                assert !WindowScope.fresh(-1,15);
                assert !WindowScope.fresh(10,9);
                assert !WindowScope.fresh(1,802);
                assert !edge(12,87,84,2358);
                assert !edge(0,490,60,1900);
                assert !edge(0,87,78,2358);
                assert !edge(0,1110,1080,1210);
                assert !edge(0,1240,1080,2400);
                assert !WindowScope.edge(1080,2400,0,87,72,2358,false,true);
                assert !WindowScope.edge(1080,2400,0,87,72,2358,true,false);
                assert !WindowScope.sameOwner(41,42,"example.app","example.app");
                assert !WindowScope.sameOwner(41,41,"example.app","other.app");
                assert !WindowScope.canRestore(41,41,"a","a",41,41,1,true);
                assert !WindowScope.canRestore(41,42,"a","a",42,42,1,false);
                assert !WindowScope.canRestore(41,41,"a","b",41,41,1,false);
                assert !WindowScope.canRestore(41,41,"a","a",41,42,1,false);
                break;
            default:throw new AssertionError("bad suite");
        }
        System.out.println(args[0]+" WindowScope OK");
    }
}
