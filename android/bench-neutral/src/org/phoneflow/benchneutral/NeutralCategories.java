package org.phoneflow.benchneutral;

/** Anonymous diagnostic subcategories only. Unknown aggregate stays unchanged. */
final class NeutralCategories {
    static final int HOVER_ENTER=0, HOVER_EXIT=1, SCROLL=2, KEY=3, OTHER_MOUSE=4, OTHER_SOURCE=5;
    private final long[] counts=new long[6];
    private boolean exhausted, hasMouse;
    private int lastMouse;
    private long mouseChanges;
    private long inc(long n) {
        if(n==Long.MAX_VALUE){exhausted=true;return n;}
        return n+1;
    }
    void record(int kind) {
        if(kind<0||kind>=counts.length){exhausted=true;return;}
        counts[kind]=inc(counts[kind]);
    }
    void mouse(int ephemeralId) {
        if(hasMouse&&lastMouse!=ephemeralId)mouseChanges=inc(mouseChanges);
        lastMouse=ephemeralId;hasMouse=true;
    }
    long get(int kind){return counts[kind];}
    long mouseChanges(){return mouseChanges;}
    boolean consistent(long unclassified){
        long n=0;
        for(long value:counts){if(value>Long.MAX_VALUE-n)return false;n+=value;}
        return !exhausted&&n==unclassified;
    }
}
