package org.phoneflow.benchneutral;

/** Offline fixture reducer for one fixed ordinary ASCII sample, abc.
 * No Android Activity, editor, key injection, key storage or device ID output.
 * The native source/focus/character inputs are hypothetical fixture evidence.
 */
final class NeutralAsciiSequence {
    private static final int[] KEYS={29,30,31}; // Android KEYCODE_A/B/C
    private int downs, ups, matched, invalid, sourceChanges;
    private int device=0;
    private boolean hasDevice, active, sealed;
    private long last=-1, downTime=-1;
    private int editorObserved,editorMatches,composing,editorFocused;
    void record(boolean down,int keyCode,int unicodeCharacter,int repeat,int modifiers,
                boolean keyboard,boolean virtualDevice,int ephemeralDevice,long ms,boolean focused) {
        if(sealed){invalid++;return;}
        if(down)downs++;else ups++;
        if(!keyboard||virtualDevice||!focused||ephemeralDevice<0||repeat!=0||modifiers!=0||ms<0
                ||(last>=0&&(ms<=last||ms-last>2000))){invalid++;return;}
        if(hasDevice&&device!=ephemeralDevice){sourceChanges++;invalid++;return;}
        device=ephemeralDevice;hasDevice=true;last=ms;
        if(matched>=KEYS.length||keyCode!=KEYS[matched]){invalid++;return;}
        if(down){
            if(active||unicodeCharacter!='a'+matched){invalid++;return;}
            active=true;downTime=ms;
        }else{
            if(!active||ms<=downTime||ms-downTime>1000){invalid++;return;}
            active=false;matched++;
        }
    }
    void interrupted(){invalid++;active=false;}
    void observeEditor(boolean exactFixedSample,boolean hasComposition,boolean focused){
        if(sealed){invalid++;return;}
        sealed=true;editorObserved=1;editorMatches=exactFixedSample?1:0;
        composing=hasComposition?1:0;editorFocused=focused?1:0;
        if(active||matched!=3||!exactFixedSample||hasComposition||!focused)invalid++;
    }
    String evidence(String nonce,long epoch,long ns){
        return "{\"version\":1,\"source_kind\":\"synthetic_ascii_sequence\",\"instance_nonce\":\""+nonce+
                "\",\"epoch\":"+epoch+",\"native_elapsed_ns\":"+ns+",\"down\":"+downs+",\"up\":"+ups+
                ",\"matched\":"+matched+",\"invalid\":"+invalid+",\"source_changes\":"+sourceChanges+
                ",\"active\":"+(active?1:0)+",\"editor_observed\":"+editorObserved+",\"editor_matches\":"+editorMatches+
                ",\"composing\":"+composing+",\"editor_focused\":"+editorFocused+
                ",\"strict_receipt_eligible\":0,\"execution_authorized\":0}";
    }
}
