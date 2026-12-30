package org.phoneflow.cast;

import java.io.IOException;

/** Session-local counters for the single reader worker. Never retain pixels or app names. */
final class ViewerFrames {
    enum Stage {
        IDLE, ENTRY, FOCUS, WINDOWS, NO_ROOT, FOREIGN, PASSWORD, MASK, ACTIVE,
        PROJECTION, BUFFER, WAIT, NO_IMAGE, COPY, BLACK, ENCODE, END_MASK, END_FOCUS,
        CHANGE, WINDOW_ID, SHEET, END_SHEET, MEMORY, OUTPUT
    }
    interface Read { byte[] get() throws Exception; }
    interface Verify { void check() throws Exception; }
    private Stage stage=Stage.IDLE;
    private int requests,delivered,retries,recovered;
    private Stage lastFailure=Stage.IDLE, lastRetry=Stage.IDLE;
    private int lastFailedAt;

    void at(Stage step){stage=step;}
    IOException blocked(Stage step){at(step);return new IOException();}
    // Accessed only from authenticated commands on the same serial listener.
    int[] counts(){return new int[]{requests,delivered,retries,recovered,lastFailedAt};}
    String failure(){return lastFailure.name();}
    String retry(){return lastRetry.name();}

    byte[] read(Read capture) throws Exception {
        requests++;
        int start=retries;
        stage=Stage.ENTRY;
        try{
            byte[] bytes=capture.get();
            if(bytes==null || bytes.length==0 || bytes.length>16000000)throw blocked(Stage.OUTPUT);
            delivered++;
            if(retries!=start)recovered++;
            return bytes;
        }catch(Exception e){
            lastFailure=stage;lastFailedAt=requests;
            throw e;
        }finally{stage=Stage.IDLE;}
    }
    // Only a missing producer frame warrants a second fresh surface. An
    // error in permissions, ownership, geometry or memory is not a timeout.
    byte[] pixels(Read fresh,Verify stillSame) throws Exception {
        try{return fresh.get();}
        catch(IOException unavailable){
            if(stage!=Stage.WAIT && stage!=Stage.NO_IMAGE && stage!=Stage.BLACK)throw unavailable;
            Stage reason=stage;
            stage=Stage.FOCUS;
            stillSame.check();
            lastRetry=reason;retries++;
            stage=Stage.PROJECTION;
            return fresh.get();
        }
    }
}
