package org.phoneflow.benchblescan;
public final class PairGateTest {
    static void check(boolean ok, String name){if(!ok)throw new AssertionError(name);}
    public static void main(String[] args){
        long now=10_000_000_000L;
        PairGate g=new PairGate();
        check(!g.eligible(now),"zero baseline");
        check(!g.mark(false,true,true,true,now,now),"wrong target");
        check(!g.mark(true,false,true,true,now,now),"wrong name");
        check(!g.mark(true,true,false,true,now,now),"no HID");
        check(!g.mark(true,true,true,false,now,now),"not connectable");
        check(!g.mark(true,true,true,true,now-2_000_000_001L,now),"late");
        check(!g.mark(true,true,true,true,now+1,now),"future");
        check(g.mark(true,true,true,true,now,now),"fresh exact compatible");
        check(!g.eligible(now+2_000_000_001L),"expired");
        check(g.mark(true,true,true,true,now+3_000_000_000L,now+3_000_000_000L),"new observation");
        g.invalidate(); check(!g.eligible(now+3_000_000_000L),"pause invalidates");
        check(g.mark(true,true,true,true,now+4_000_000_000L,now+4_000_000_000L),"fresh after invalidate");
        check(g.consume(now+4_000_000_000L),"explicit consume");
        check(g.consumed() && !g.eligible(now+4_000_000_000L),"single use");
        check(!g.mark(true,true,true,true,now+5_000_000_000L,now+5_000_000_000L),"no automatic rearm");
        check(!g.consume(now+5_000_000_000L),"no replay");
        System.out.println("PairGate passed: identity/attributes/freshness/expiry/pause/single-use");
    }
}
