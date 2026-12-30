package org.phoneflow.cast;

import java.io.IOException;
import java.nio.ByteBuffer;

public final class ViewerPixelsTest {
    private static void image(int w,int h,int pad,boolean direct) throws Exception {
        int row=w*4,stride=row+pad,start=9,total=start+stride*(h-1)+row;
        ByteBuffer src=direct?ByteBuffer.allocateDirect(total):ByteBuffer.allocate(total);
        for(int y=0;y<h;y++)
            for(int x=0;x<row;x++)src.put(start+y*stride+x,(byte)(x*3+y*7));
        src.position(start);
        int[] lines={0},blocks={0};
        ViewerPixels.transfer(src.asReadOnlyBuffer(),stride,w,h,(top,num,data)->{
            assert top==lines[0] && num>0 && data.remaining()==row*num;
            if(pad!=0 && h>1)assert data.capacity()<=ViewerPixels.BUDGET;
            for(int y=top;y<top+num;y++)
                for(int x=0;x<row;x++)assert data.get()==(byte)(x*3+y*7);
            blocks[0]++;
            lines[0]+=num;
        });
        assert lines[0]==h && src.position()==start && src.limit()==total;
        if(pad==0)assert blocks[0]==1;
        if(pad>0 && row*h>ViewerPixels.BUDGET)assert blocks[0]>1;
    }
    private static void refuse(int w,int h,int stride,int bytes) throws Exception {
        try{
            ViewerPixels.transfer(ByteBuffer.allocate(bytes),stride,w,h,(top,n,b)->{
                throw new AssertionError("invalid buffer passed to output");
            });
            throw new AssertionError("accepted invalid plane");
        }catch(IOException expected){}
    }
    public static void main(String[] args) throws Exception {
        if(!ViewerPixelsTest.class.desiredAssertionStatus())throw new AssertionError("use -ea");
        switch(args[0]){
            case "Product":
                image(1080,2400,32,true);
                image(1080,2400,0,true);
                assert ViewerRecovery.powerHint(false,false).isEmpty();
                assert ViewerRecovery.powerHint(false,true).contains("省电");
                break;
            case "Compatibility":
                image(1,1,4,false);
                image(721,1537,28,false);
                image(1440,3120,64,true);
                image(2400,1080,48,true);
                assert ViewerRecovery.powerHint(true,true).contains("限制");
                assert ViewerRecovery.crashCode(new OutOfMemoryError()).equals("oom");
                for(String key:new String[]{"crash","pressure","oom"})
                    assert !ViewerRecovery.explain(ViewerRecovery.previous(key)).isEmpty();
                break;
            case "Counterexamples":
                refuse(0,4,4,16);refuse(10,-1,40,40);refuse(1,2,3,8);
                refuse(8,2,48,79);refuse(1,2,Integer.MAX_VALUE,8);
                refuse(Integer.MAX_VALUE,2,Integer.MAX_VALUE,8);
                refuse(3500,3000,14000,8);
                int[] signals={0};
                try{
                    ViewerPixels.read(()->{throw new OutOfMemoryError();},()->signals[0]++);
                    throw new AssertionError("published failed capture");
                }catch(IOException expected){assert signals[0]==1;}
                assert ViewerPixels.read(()->new byte[]{37},()->signals[0]++)[0]==37 && signals[0]==1;
                String marker=ViewerRecovery.crashCode(new IllegalStateException("private test content"));
                assert marker.equals("crash") && !ViewerRecovery.explain(marker).contains("private");
                assert ViewerRecovery.explain("arbitrary value").isEmpty();
                break;
            default:throw new AssertionError("unknown group");
        }
        System.out.println(args[0]+" ViewerPixels OK");
    }
}
