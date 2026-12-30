package org.phoneflow.cast;

import java.io.IOException;
import java.net.*;
import javax.net.ssl.*;

/** No device or credentials. Bind sockets to local loopback only. */
public final class ViewerRecoveryTest {
    private static SSLServerSocket open(InetAddress local,int port) throws Exception {
        SSLServerSocket s=(SSLServerSocket)SSLServerSocketFactory.getDefault().createServerSocket();
        s.setReuseAddress(true);
        s.bind(new InetSocketAddress(local,port),4);
        s.setSoTimeout(250);
        return s;
    }
    public static void main(String[] args) throws Exception {
        if(!ViewerRecoveryTest.class.desiredAssertionStatus())throw new AssertionError("use -ea");
        ViewerRecovery r=new ViewerRecovery();
        switch(args[0]){
            case "Product":
                assert r.begin();
                r.bound();
                assert r.bindings()==1 && !r.begin() && !r.changed();
                assert r.failed(true)==500;
                assert r.begin();
                r.bound();
                assert r.bindings()==2;
                r.available("wifi");
                assert r.restriction("wifi",true);
                assert r.blocked() && r.blocks()==1 && !r.changed();
                assert r.failed(true)<0 && !r.begin();
                assert r.restriction("wifi",false) && r.changed() && r.begin();
                r.bound();
                assert r.bindings()==3 && !r.blocked();
                assert ViewerRecovery.previous("active").equals("interrupted");
                assert ViewerRecovery.explain("manual").isEmpty();
                break;
            case "Compatibility":
                for(int delay:new int[]{500,1000,2000,4000,8000,15000,30000}){
                    assert r.begin();
                    assert r.failed(false)==delay;
                }
                assert r.begin() && r.failed(false)<0;
                // Unblocking Wi-Fi need not change its address or link properties.
                r.available("a");
                for(int i=0;i<8;i++){assert r.begin();r.failed(false);}
                assert r.restriction("a",true);
                assert !r.changed() && !r.begin();
                assert r.restriction("a",false) && r.changed();
                assert r.begin() && r.failed(false)==500;
                // The old listener can still be unwinding when access returns.
                assert r.begin() && r.restriction("a",true);
                assert r.restriction("a",false) && !r.changed() && !r.begin();
                assert r.failed(false)==500;
                assert r.restriction("a",true);
                r.lost("a");
                assert !r.restriction("a",false) && !r.begin();
                r.available("b");
                assert !r.blocked() && r.blocks()==3;
                assert r.changed() && r.begin();
                r.bound();
                assert r.failed(false)==500;
                assert r.begin() && r.failed(true)==500;
                // Prove the previous TLS listener can fail and release its real port.
                InetAddress loop=InetAddress.getLoopbackAddress();
                assert r.begin();
                int port;
                try(SSLServerSocket listener=open(loop,0)){
                    port=listener.getLocalPort();
                    r.bound();
                    listener.close();
                    try{
                        ViewerSession.once(listener,s->{throw new AssertionError("unexpected client");});
                        throw new AssertionError("failure hidden");
                    }catch(IOException expected){assert r.failed(true)==500;}
                }
                assert r.begin();
                try(SSLServerSocket listener=open(loop,port)){
                    r.bound();
                    assert listener.getLocalPort()==port && listener.isBound();
                    ViewerSession.once(listener,s->{throw new AssertionError("unexpected client");});
                    assert !listener.isClosed();
                }
                break;
            case "Counterexamples":
                ViewerRecovery second=new ViewerRecovery();
                second.available("old");
                second.available("new");
                assert !second.restriction("old",true);
                assert second.restriction("new",true);
                second.lost("old");
                second.available("new");
                assert !second.restriction("old",false) && !second.restriction("new",true);
                assert !second.restriction(null,false) && second.blocks()==1;
                assert second.blocked() && !second.changed() && !second.begin();
                second.stop();
                second.available("other");
                assert !second.restriction("new",false) && !second.begin();
                assert r.begin() && r.failed(false)>0;
                r.stop();
                assert !r.changed() && !r.begin() && r.failed(false)<0;
                r.bound();
                assert r.bindings()==0;
                ViewerRecovery closed=new ViewerRecovery();
                assert closed.begin();
                closed.bound();
                closed.stop();
                assert closed.failed(true)<0 && !closed.begin() && !closed.changed();
                for(String why:new String[]{"reader","permission","identity","projection","startup","system","interrupted"}){
                    assert why.equals(ViewerRecovery.previous(why));
                    assert !ViewerRecovery.explain(why).isEmpty();
                }
                break;
            default:throw new AssertionError("unknown group");
        }
        System.out.println(args[0]+" ViewerRecovery OK");
    }
}
