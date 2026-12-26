package org.phoneflow.benchneutral;
public final class NeutralEpochTest {
    private static void check(boolean condition) { if(!condition) throw new AssertionError(); }
    public static void main(String[] args) throws Exception {
        NeutralEpoch n=new NeutralEpoch();
        NeutralEpoch.Snapshot first=n.snapshot();
        check(first.sequence==1 && first.epoch==0 && first.zero());
        n.changed(); n.changed();
        NeutralEpoch.Snapshot second=n.snapshot();
        check(second.sequence==2 && second.epoch==2 && second.zero());
        n.recordMove(false); n.recordMove(true); n.recordButton(); n.recordTouch(); n.recordUnclassified();
        NeutralEpoch.Snapshot third=n.snapshot();
        check(third.sequence==3 && third.epoch==7 && !third.zero());
        check(third.moves==2 && third.buttons==1 && third.touchOrPen==1 &&
                third.unclassified==1 && third.positiveX==1);
        NeutralEpoch.Snapshot peek=n.peek();
        check(peek.sequence==3 && peek.epoch==7 && !peek.zero());
        check(n.snapshot().sequence==4);
        NeutralEpoch saturated=new NeutralEpoch();
        java.lang.reflect.Field e=NeutralEpoch.class.getDeclaredField("epoch");
        e.setAccessible(true); e.setLong(saturated,Long.MAX_VALUE);
        saturated.changed(); NeutralEpoch.Snapshot max=saturated.snapshot();
        check(max.epoch==Long.MAX_VALUE && max.exhausted && !max.zero());
        java.lang.reflect.Field q=NeutralEpoch.class.getDeclaredField("sequence");
        q.setAccessible(true); q.setLong(saturated,Long.MAX_VALUE);
        check(saturated.snapshot().sequence==Long.MAX_VALUE);
        NeutralCategories categories=new NeutralCategories();
        categories.mouse(11);categories.mouse(11);categories.mouse(12);
        check(categories.mouseChanges()==1);
        categories.record(NeutralCategories.HOVER_ENTER);
        categories.record(NeutralCategories.HOVER_EXIT);
        categories.record(NeutralCategories.SCROLL);
        categories.record(NeutralCategories.KEY);
        categories.record(NeutralCategories.OTHER_MOUSE);
        categories.record(NeutralCategories.OTHER_SOURCE);
        check(categories.consistent(6) && !categories.consistent(5));
        check(categories.get(NeutralCategories.HOVER_ENTER)==1 && categories.get(NeutralCategories.HOVER_EXIT)==1);
        // Diagnostic categories never erase original epoch's unknown evidence.
        NeutralEpoch conservative=new NeutralEpoch();conservative.recordUnclassified();
        check(!conservative.peek().zero() && conservative.peek().unclassified==1);
        categories.record(-1);check(!categories.consistent(6));
        System.out.println("NeutralEpochTest and category detail: PASS");
    }
}
