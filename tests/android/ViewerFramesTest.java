package org.phoneflow.cast;

import java.io.IOException;
import java.util.Arrays;
import static org.phoneflow.cast.ViewerFrames.Stage;

public final class ViewerFramesTest {
    private static void expect(ViewerFrames f,int... values){
        assert Arrays.equals(values,f.counts()):Arrays.toString(f.counts());
    }
    private static void rejects(ViewerFrames f,ViewerFrames.Read op,String reason) throws Exception {
        try{f.read(op);throw new AssertionError("unexpected data");}
        catch(IOException denied){assert reason.equals(f.failure()):f.failure();}
    }
    public static void main(String[] args) throws Exception {
        ViewerFrames f=new ViewerFrames();
        int[] tries={0},checks={0};
        switch(args[0]){
            case "Product":
                byte[] initial={42};
                assert f.read(()->f.pixels(()->initial,()->checks[0]++))==initial;
                expect(f,1,1,0,0,0);
                assert checks[0]==0;
                for(Stage cause:new Stage[]{Stage.WAIT,Stage.NO_IMAGE,Stage.BLACK}){
                    tries[0]=0;
                    byte[] result=f.read(()->f.pixels(()->{
                        if(++tries[0]==1)throw f.blocked(cause);
                        assert checks[0]>0;
                        return new byte[]{55};
                    },()->checks[0]++));
                    assert tries[0]==2 && result[0]==55 && f.retry().equals(cause.name());
                }
                expect(f,4,4,3,3,0);
                assert checks[0]==3;
                break;
            case "Compatibility":
                rejects(f,()->f.pixels(()->{
                    tries[0]++;
                    throw f.blocked(Stage.NO_IMAGE);
                },()->checks[0]++),"NO_IMAGE");
                assert tries[0]==2 && checks[0]==1;
                expect(f,1,0,1,0,1);
                assert f.read(()->new byte[]{7})[0]==7;
                expect(f,2,1,1,0,1);
                assert f.failure().equals("NO_IMAGE");
                expect(new ViewerFrames(),0,0,0,0,0);
                rejects(f,()->new byte[0],"OUTPUT");
                rejects(f,()->new byte[16000001],"OUTPUT");
                expect(f,4,1,1,0,4);
                break;
            case "Counterexamples":
                for(Stage denied:Stage.values()){
                    if(denied==Stage.WAIT || denied==Stage.NO_IMAGE || denied==Stage.BLACK)continue;
                    tries[0]=0;
                    rejects(f,()->f.pixels(()->{
                        tries[0]++;
                        throw f.blocked(denied);
                    },()->checks[0]++),denied.name());
                    assert checks[0]==0 && tries[0]==1;
                    rejects(f,()->f.pixels(()->{
                        tries[0]++;
                        throw f.blocked(Stage.WAIT);
                    },()->{throw f.blocked(denied);}),denied.name());
                    assert tries[0]==2;
                }
                assert f.counts()[1]==0 && f.counts()[2]==0;
                // New frame completed but the same owner's final proof changed.
                rejects(f,()->{
                    f.pixels(()->{if(++checks[0]==1)throw f.blocked(Stage.BLACK);return new byte[]{5};},()->{});
                    throw f.blocked(Stage.CHANGE);
                },"CHANGE");
                assert f.counts()[2]==1 && f.counts()[3]==0;
                break;
            default:throw new AssertionError();
        }
        System.out.println(args[0]+" ViewerFrames OK");
    }
}
