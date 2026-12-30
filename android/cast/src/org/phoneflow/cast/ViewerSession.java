package org.phoneflow.cast;

import java.io.IOException;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;

/** One connection on the viewer's TLS listener. A failed peer cannot stop projection. */
final class ViewerSession {
    private ViewerSession() {}
    interface Handler {void handle(Socket client) throws Exception;}

    static void once(ServerSocket listener,Handler handler) throws IOException {
        Socket peer;
        try{peer=listener.accept();}
        catch(SocketTimeoutException idle){return;}
        // Listener errors must reach the owner. Only the accepted peer is expendable.
        try(Socket client=peer){
            if(client.getInetAddress()==null || !client.getInetAddress().isSiteLocalAddress())return;
            client.setSoTimeout(3500);
            try{handler.handle(client);}catch(Exception rejected){}
        }catch(IOException disconnected){}
    }
}
