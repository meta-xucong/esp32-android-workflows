package org.phoneflow.benchneutral;

/** Synthetic source rows made by the existing reducers, NEVER Android/device evidence. */
public final class NeutralGestureReplayFixture {
    private static final String N="11111111111111111111111111111111";
    private final NeutralEpoch epoch=new NeutralEpoch();
    private final NeutralCategories categories=new NeutralCategories();
    private final NeutralGestures gestures=new NeutralGestures();
    private static final int D=NeutralGestures.DOWN,U=NeutralGestures.UP,M=NeutralGestures.MOVE,
            P=NeutralGestures.BUTTON_PRESS,R=NeutralGestures.BUTTON_RELEASE,S=NeutralGestures.SCROLL;

    private void state(long ns){
        NeutralEpoch.Snapshot s=epoch.snapshot();
        System.out.println("Row: 0 version=1, source_kind=native_lab_prototype, instance_nonce="+N+
                ", sequence="+s.sequence+", native_elapsed_ns="+ns+", epoch="+s.epoch+
                ", callbacks_registered=1, continuity_verified=0, awake=1, display_on=1, secure=0, unlocked=1, foreground=1, visible=1"+
                ", mouse_moves="+s.moves+", mouse_buttons="+s.buttons+", touch_pen="+s.touchOrPen+
                ", unclassified="+s.unclassified+", positive_x="+s.positiveX+", zero="+(s.zero()?1:0));
    }
    private void detail(long ns){
        NeutralEpoch.Snapshot s=epoch.peek();
        long[] g=gestures.counts();
        System.out.println("Row: 0 version=1, source_kind=native_lab_gestures, instance_nonce="+N+
                ", epoch="+s.epoch+", native_elapsed_ns="+ns+", down="+g[0]+", up="+g[1]+", button_press="+g[2]+", button_release="+g[3]+
                ", moves="+g[4]+", click_candidate="+g[5]+", hold_candidate="+g[6]+", drag_candidate="+g[7]+", scroll_up="+g[8]+
                ", scroll_down="+g[9]+", invalid="+g[10]+", active="+(gestures.active()?1:0)+", exhausted="+(gestures.exhausted()?1:0)+
                ", strict_receipt_eligible=0, execution_authorized=0");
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
    private void bracket(long ns){state(ns);detail(ns+10_000_000L);category(ns+20_000_000L);state(ns+30_000_000L);}
    private void event(int kind,int id,long ms,float x,int button,float v){
        categories.mouse(id);
        if(kind==S){epoch.recordUnclassified();categories.record(NeutralCategories.SCROLL);}
        else epoch.recordButton();
        gestures.record(kind,id,ms,x,.5f,button,1,v,0);
    }
    private void click(){event(D,9,100,.25f,1,0);event(P,9,100,.25f,1,0);event(R,9,150,.25f,0,0);event(U,9,150,.25f,0,0);}
    private void fixture(String name){
        epoch.changed();bracket(1_000_000_000L);
        switch(name){
            case "click":click();break;
            case "hold":event(D,9,100,.25f,1,0);event(U,9,800,.25f,0,0);break;
            case "drag":event(D,9,100,.25f,1,0);event(M,9,200,.50f,1,0);event(M,9,250,.75f,1,0);event(U,9,300,.75f,0,0);break;
            case "scroll_up":event(S,9,100,.25f,0,1);break;
            case "scroll_down":event(S,9,100,.25f,0,-1);break;
            case "generic_only":event(P,9,100,.25f,1,0);event(R,9,150,.25f,0,0);break;
            case "mixed":click();event(S,9,200,.25f,0,1);break;
            case "foreign":event(D,9,100,.25f,1,0);event(U,10,150,.25f,0,0);break;
            case "lifecycle":click();epoch.changed();gestures.interrupted();break;
            default:throw new IllegalArgumentException("fixed fixture required");
        }
        bracket(3_000_000_000L);
    }
    public static void main(String[] args){if(args.length!=1)throw new IllegalArgumentException();new NeutralGestureReplayFixture().fixture(args[0]);}
}
