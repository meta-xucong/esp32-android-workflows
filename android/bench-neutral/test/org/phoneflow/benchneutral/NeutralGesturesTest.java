package org.phoneflow.benchneutral;

public final class NeutralGesturesTest {
    private static final int D=NeutralGestures.DOWN,U=NeutralGestures.UP,M=NeutralGestures.MOVE,
        P=NeutralGestures.BUTTON_PRESS,R=NeutralGestures.BUTTON_RELEASE,S=NeutralGestures.SCROLL;
    private static void check(boolean value){if(!value)throw new AssertionError();}
    private static void event(NeutralGestures g,int type,int id,long ms,float x,float y,int state){
        g.record(type,id,ms,x,y,state,1,0,0);
    }
    private static void at(NeutralGestures g,int type,long ms,float x,int state){event(g,type,10,ms,x,.5f,state);}
    public static void main(String[] args){
        NeutralGestures n=new NeutralGestures();
        at(n,D,10,.25f,1);at(n,P,10,.25f,1);at(n,R,100,.25f,0);at(n,U,100,.25f,0);
        long[] a=n.counts();
        check(a[0]==1&&a[1]==1&&a[2]==1&&a[3]==1&&a[5]==1&&a[6]==0&&a[7]==0&&a[10]==0);
        // A real stationary hold qualifies only within the explicit 500–2000ms range.
        at(n,D,200,.25f,1);at(n,M,700,.26f,1);at(n,U,700,.25f,0);
        at(n,D,800,.25f,1);at(n,M,900,.50f,1);at(n,M,1000,.75f,1);at(n,U,1100,.75f,0);
        n.record(S,10,1200,.25f,.5f,0,0,1,0);n.record(S,10,1300,.75f,.5f,0,0,-1,0);
        a=n.counts();check(a[5]==1&&a[6]==1&&a[7]==1&&a[8]==1&&a[9]==1&&a[10]==0&&!n.active());
        // Never manufacture a press from Android generic button callback alone.
        NeutralGestures noTouch=new NeutralGestures();
        at(noTouch,P,1,.25f,1);at(noTouch,R,100,.25f,0);
        check(noTouch.counts()[5]==0&&noTouch.counts()[6]==0&&noTouch.counts()[7]==0);
        // Wrong target, displacement returning to A, incomplete/cancelled, too
        // long, wrong button/source and time regression cannot make candidates.
        NeutralGestures bad=new NeutralGestures();
        at(bad,D,1,.75f,1);at(bad,U,10,.25f,0);
        at(bad,D,20,.25f,1);at(bad,M,25,.50f,1);at(bad,U,30,.25f,0);
        at(bad,D,31,.25f,1);at(bad,U,35,.75f,0); // No MOVE: no drag inference.
        at(bad,D,40,.25f,1);bad.interrupted();at(bad,U,50,.25f,0);
        at(bad,D,60,.25f,1);at(bad,U,2061,.25f,0);
        at(bad,D,2100,.25f,2);at(bad,U,2200,.25f,0);
        at(bad,D,2300,.25f,1);event(bad,U,11,2400,.25f,.5f,0);
        event(bad,D,11,2500,.25f,.5f,1);event(bad,U,11,2499,.25f,.5f,0);bad.interrupted();
        event(bad,D,11,2600,.25f,.5f,1);bad.otherSource();event(bad,U,11,2700,.25f,.5f,0);
        event(bad,D,11,2800,.25f,.5f,1);event(bad,D,11,2810,.25f,.5f,1);event(bad,U,11,2900,.25f,.5f,0);
        bad.record(S,11,3000,.25f,.5f,0,0,0,1);
        bad.record(S,11,3010,.25f,.5f,0,0,Float.NaN,0);
        bad.record(S,11,3020,Float.NaN,.5f,0,0,1,0);
        a=bad.counts();check(a[5]==0&&a[6]==0&&a[7]==0&&a[8]==0&&a[9]==0&&a[10]>=10&&!bad.active());
        // Snapshots are copies, and lifecycle invalidation does not reset history.
        a[10]=0;check(bad.counts()[10]>=10);
        check(NeutralGestures.target(.1f,.3f)==NeutralGestures.A&&NeutralGestures.target(.9f,.7f)==NeutralGestures.B);
        check(NeutralGestures.target(Float.POSITIVE_INFINITY,.5f)==NeutralGestures.OUT);
        System.out.println("NeutralGesturesTest: candidate-only fixed targets, dual event family and negative evidence PASS");
    }
}
