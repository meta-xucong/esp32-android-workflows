package org.phoneflow.cast;

import java.io.IOException;
import java.net.*;

/** Deterministic socket failures, without a network, TLS keys or a handset. */
public final class ViewerSessionTest {
    static final class Peer extends Socket {
        final InetAddress address;
        int timeout,closes;
        boolean setupFailure,closeFailure;
        Peer(String ip) throws Exception {address=ip==null?null:InetAddress.getByName(ip);}
        @Override public InetAddress getInetAddress(){return address;}
        @Override public void setSoTimeout(int limit) throws SocketException {
            if(setupFailure)throw new SocketException("peer gone");
            timeout=limit;
        }
        @Override public void close() throws IOException {
            closes++;
            if(closeFailure)throw new IOException("disconnected on close");
        }
    }
    static final class Listener extends ServerSocket {
        Peer next;
        Listener() throws IOException {super();}
        @Override public Socket accept() throws IOException {
            if(isClosed())throw new SocketException("listener closed");
            if(next==null)throw new SocketTimeoutException();
            Peer result=next;
            next=null;
            return result;
        }
    }
    static int served;
    static void serve(Socket s){
        assert ((Peer)s).timeout==3500;
        served++;
    }
    static void healthy(Listener l) throws Exception {
        int before=served;
        Peer client=l.next=new Peer("192.168.1.2");
        ViewerSession.once(l,ViewerSessionTest::serve);
        assert client.closes==1 && served==before+1 && !l.isClosed();
    }
    public static void main(String[] args) throws Exception {
        if(!ViewerSessionTest.class.desiredAssertionStatus())throw new AssertionError("use -ea");
        try(Listener l=new Listener()){
            switch(args[0]){
                case "Product":
                    healthy(l);
                    ViewerSession.once(l,ViewerSessionTest::serve);
                    assert served==1;
                    healthy(l);
                    break;
                case "Compatibility":
                    Peer early=l.next=new Peer("10.0.0.1");
                    early.setupFailure=true;
                    ViewerSession.once(l,ViewerSessionTest::serve);
                    assert early.closes==1 && served==0;
                    healthy(l);
                    Peer late=l.next=new Peer("172.16.0.2");
                    late.closeFailure=true;
                    ViewerSession.once(l,ViewerSessionTest::serve);
                    assert late.closes==1 && served==2;
                    healthy(l);
                    Peer mid=l.next=new Peer("10.1.2.3");
                    ViewerSession.once(l,s->{throw new IOException("peer lost");});
                    assert mid.closes==1;
                    healthy(l);
                    break;
                case "Counterexamples":
                    for(String ip:new String[]{null,"127.0.0.1","203.0.113.4","169.254.1.2"}){
                        Peer other=l.next=new Peer(ip);
                        other.closeFailure=true;
                        ViewerSession.once(l,ViewerSessionTest::serve);
                        assert other.closes==1 && served==0 && other.timeout==0;
                    }
                    healthy(l);
                    l.close();
                    try{
                        ViewerSession.once(l,ViewerSessionTest::serve);
                        throw new AssertionError("listener failure hidden");
                    }catch(SocketException expected){assert served==1;}
                    break;
                default:throw new AssertionError("unknown group");
            }
        }
        System.out.println(args[0]+" ViewerSession OK");
    }
}
