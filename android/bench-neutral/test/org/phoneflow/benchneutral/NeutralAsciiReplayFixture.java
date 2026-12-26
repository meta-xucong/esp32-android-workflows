package org.phoneflow.benchneutral;

/** Synthetic cross-runtime rows; deliberately no runtime Android evidence source. */
public final class NeutralAsciiReplayFixture {
    private static final String N="11111111111111111111111111111111";
    private final NeutralEpoch epoch=new NeutralEpoch();
    private final NeutralCategories categories=new NeutralCategories();
    private final NeutralAsciiSequence sequence=new NeutralAsciiSequence();
    private void state(long ns){
        NeutralEpoch.Snapshot s=epoch.snapshot();
        System.out.println("Row: 0 version=1, source_kind=native_lab_prototype, instance_nonce="+N+
                ", sequence="+s.sequence+", native_elapsed_ns="+ns+", epoch="+s.epoch+
                ", callbacks_registered=1, continuity_verified=0, awake=1, display_on=1, secure=0, unlocked=1, foreground=1, visible=1"+
                ", mouse_moves="+s.moves+", mouse_buttons="+s.buttons+", touch_pen="+s.touchOrPen+
                ", unclassified="+s.unclassified+", positive_x="+s.positiveX+", zero="+(s.zero()?1:0));
    }
    private void category(long ns){
        NeutralEpoch.Snapshot s=epoch.peek();
        System.out.println("Row: 0 version=1, source_kind=native_lab_categories, instance_nonce="+N+
                ", native_elapsed_ns="+ns+", epoch="+s.epoch+", unclassified="+s.unclassified+
                ", hover_enter="+categories.get(NeutralCategories.HOVER_ENTER)+", hover_exit="+categories.get(NeutralCategories.HOVER_EXIT)+
                ", scroll="+categories.get(NeutralCategories.SCROLL)+", key="+categories.get(NeutralCategories.KEY)+
                ", other_mouse="+categories.get(NeutralCategories.OTHER_MOUSE)+", other_source="+categories.get(NeutralCategories.OTHER_SOURCE)+
                ", mouse_source_changes="+categories.mouseChanges()+", consistent="+(categories.consistent(s.unclassified)?1:0));
    }
    private void bracket(long ns){
        state(ns);System.out.println(sequence.evidence(N,epoch.peek().epoch,ns+10_000_000L));
        category(ns+20_000_000L);state(ns+30_000_000L);
    }
    private void event(boolean down,int key,int unicode,int repeat,int modifiers,boolean keyboard,boolean virtual,int device,long ms,boolean focused){
        epoch.recordUnclassified();categories.record(NeutralCategories.KEY);
        sequence.record(down,key,unicode,repeat,modifiers,keyboard,virtual,device,ms,focused);
    }
    private void run(String mode){
        bracket(1_000_000_000L);
        for(int i=0;i<3;i++){
            int key=29+i;long t=100+200*i;
            event(true,mode.equals("wrong_key")&&i==1?50:key,'a'+i,mode.equals("repeat")&&i==0?1:0,
                mode.equals("modifier")&&i==0?1:0,!mode.equals("wrong_source"),mode.equals("virtual"),mode.equals("foreign")&&i==1?9:7,t,true);
            if(!mode.equals("missing_up")||i!=2)
                event(false,key,0,0,0,true,false,7,t+80,!mode.equals("focus"));
        }
        if(mode.equals("lifecycle")){epoch.changed();sequence.interrupted();}
        if(mode.equals("duplicate"))event(true,29,'a',0,0,true,false,7,800,true);
        sequence.observeEditor(!mode.equals("mismatch"),mode.equals("composing"),!mode.equals("focus"));
        bracket(3_000_000_000L);
    }
    public static void main(String[] args){new NeutralAsciiReplayFixture().run(args.length==1?args[0]:"valid");}
}
