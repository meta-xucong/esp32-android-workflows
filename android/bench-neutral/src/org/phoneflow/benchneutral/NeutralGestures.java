package org.phoneflow.benchneutral;

/** Pure fixed-surface evidence reducer. Counts Android events, never physical reports. */
final class NeutralGestures {
    static final int DOWN=1, UP=2, MOVE=3, CANCEL=4, BUTTON_PRESS=5, BUTTON_RELEASE=6, SCROLL=7;
    static final int A=1,B=2,OUT=0;
    static final long MAX_HOLD_MS=2000, MIN_HOLD_MS=500;
    private long down,up,buttonPress,buttonRelease,moves,click,hold,drag,scrollUp,scrollDown,invalid;
    private boolean active,invalidated,hasDevice,exhausted,displaced,sawHeldMove;
    private int device;
    private long started,lastTime=-1;
    private float startX,startY;

    private long inc(long n){if(n==Long.MAX_VALUE){exhausted=true;return n;}return n+1;}
    private void bad(){invalid=inc(invalid);if(active)invalidated=true;}
    private boolean source(int id){if(hasDevice&&id!=device){bad();device=id;return false;} device=id;hasDevice=true;return true;}
    static int target(float x,float y){
        if(!Float.isFinite(x)||!Float.isFinite(y)||x<0||x>1||y<0||y>1)return OUT;
        if(y<.30f||y>.70f)return OUT;
        return x>=.10f&&x<=.40f?A:x>=.60f&&x<=.90f?B:OUT;
    }
    private boolean moved(float x,float y){return !Float.isFinite(x)||!Float.isFinite(y)||Math.abs(x-startX)>.03f||Math.abs(y-startY)>.03f;}
    void interrupted(){if(active){bad();active=false;invalidated=false;}}
    void otherSource(){bad();}

    /** Buttons are canonical touch-stream DOWN/UP only. Generic button actions are diagnostics. */
    void record(int kind,int id,long ms,float x,float y,int state,int actionButton,float vertical,float horizontal){
        if(exhausted)return;
        if(ms<0||ms<lastTime){bad();return;}
        lastTime=ms;
        boolean same=source(id);
        switch(kind){
        case DOWN:
            down=inc(down);
            if(active){bad();return;}
            active=true;invalidated=!same;displaced=false;sawHeldMove=false;started=ms;startX=x;startY=y;
            if(target(x,y)!=A||state!=1)bad();
            break;
        case MOVE:
            moves=inc(moves);
            if(active){
                if(!same||state!=1||target(x,y)==OUT && (!Float.isFinite(x)||!Float.isFinite(y)||x<0||x>1||y<0||y>1))bad();
                if(moved(x,y)){displaced=true;sawHeldMove=true;}
                if(ms-started>MAX_HOLD_MS)bad();
            } else if(state!=0)bad();
            break;
        case UP:
            up=inc(up);
            if(!active){bad();break;}
            long duration=ms-started;
            if(!same||state!=0||duration<=0||duration>MAX_HOLD_MS)bad();
            if(moved(x,y))displaced=true;
            if(!invalidated){
                int end=target(x,y);
                if(end==A&&!displaced){if(duration<MIN_HOLD_MS)click=inc(click);else hold=inc(hold);}
                else if(end==B&&displaced&&sawHeldMove)drag=inc(drag);
                else bad();
            }
            active=false;invalidated=false;break;
        case BUTTON_PRESS:
            buttonPress=inc(buttonPress);
            if(!same||actionButton!=1||state!=1)bad();
            break;
        case BUTTON_RELEASE:
            buttonRelease=inc(buttonRelease);
            if(!same||actionButton!=1||state!=0)bad();
            break;
        case SCROLL:
            if(!same||active||state!=0||target(x,y)==OUT||!Float.isFinite(vertical)||!Float.isFinite(horizontal)||horizontal!=0||vertical==0){bad();break;}
            if(vertical>0)scrollUp=inc(scrollUp);else scrollDown=inc(scrollDown);
            break;
        case CANCEL:
            bad();active=false;invalidated=false;break;
        default:bad();
        }
    }
    /** No event times, device identifiers, coordinates, content or raw reports leave this reducer. */
    long[] counts(){return new long[]{down,up,buttonPress,buttonRelease,moves,click,hold,drag,scrollUp,scrollDown,invalid};}
    boolean active(){return active;}
    boolean exhausted(){return exhausted;}
}
