package org.phoneflow.cast;

import java.io.IOException;
import java.nio.ByteBuffer;

/** Transfer only visible RGBA bytes. The screen may be padded except on its last line. */
final class ViewerPixels {
    private ViewerPixels(){}
    interface Sink {void copy(int top,int rows,ByteBuffer rgba);}
    static final int BUDGET=128*1024;
    interface Capture {byte[] get() throws Exception;}
    static byte[] read(Capture frame,Runnable failed) throws Exception {
        try{return frame.get();}
        catch(OutOfMemoryError allocation){
            // The request has already unwound and released its frame resources.
            // Never publish a partial frame or reuse an earlier screenshot.
            failed.run();
            throw new IOException();
        }
    }
    static void transfer(ByteBuffer pixels,int stride,int width,int height,Sink sink) throws IOException {
        if(width<=0 || height<=0 || (long)width*height>9000000 || stride<width*4)throw new IOException();
        int bytes=width*4;
        long last=(long)stride*(height-1)+bytes;
        if(last>pixels.remaining())throw new IOException();
        ByteBuffer source=pixels.slice();
        if(stride==bytes || height==1){
            source.limit((int)last);
            sink.copy(0,height,source);
            return;
        }
        int lines=Math.min(height,BUDGET/bytes);
        if(lines==0)throw new IOException();
        ByteBuffer tile=ByteBuffer.allocateDirect(lines*bytes);
        for(int top=0;top<height;top+=lines){
            int count=Math.min(lines,height-top);
            tile.clear();
            for(int row=0;row<count;row++){
                int offset=(top+row)*stride;
                source.limit(offset+bytes);
                source.position(offset);
                tile.put(source);
            }
            tile.flip();
            sink.copy(top,count,tile);
        }
    }
}
