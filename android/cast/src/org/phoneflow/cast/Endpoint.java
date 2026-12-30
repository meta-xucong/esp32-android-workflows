package org.phoneflow.cast;

import android.bluetooth.*;
import android.content.*;
import android.os.*;
import android.security.keystore.*;
import android.view.*;
import java.io.*;
import java.net.*;
import java.security.*;
import java.security.spec.ECGenParameterSpec;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.net.ssl.*;
import org.json.JSONObject;

/** One bounded, read-only request per TLS connection. No dispatcher to Android commands. */
final class Endpoint {
    private final Share service;
    private volatile InetAddress ip;
    private final SharedPreferences prefs;
    private final SSLContext tls;
    private final String pin,code;
    private final long expires;
    private volatile int attempts;
    private volatile String handshake="";

    Endpoint(Share s,InetAddress address) throws Exception {
        service=s;ip=address;prefs=s.getSharedPreferences("view",0);
        String alias="cast";
        KeyStore keys=KeyStore.getInstance("AndroidKeyStore");keys.load(null);
        if(!keys.containsAlias(alias)){
            KeyPairGenerator gen=KeyPairGenerator.getInstance("EC","AndroidKeyStore");
            gen.initialize(new KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_SIGN|KeyProperties.PURPOSE_VERIFY)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                // Conscrypt passes the TLS transcript digest to AndroidKeyStore.
                // Also authorize prehashed input for this dedicated TLS key.
                .setDigests(KeyProperties.DIGEST_NONE,KeyProperties.DIGEST_SHA256,
                            KeyProperties.DIGEST_SHA384,KeyProperties.DIGEST_SHA512)
                .build());
            gen.generateKeyPair();keys.load(null);
        }
        pin=hash(keys.getCertificate(alias).getEncoded());
        KeyManagerFactory factory=KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        factory.init(keys,null);
        tls=SSLContext.getInstance("TLS");tls.init(factory.getKeyManagers(),null,null);
        code=String.format(Locale.US,"%08d",new SecureRandom().nextInt(100000000));
        expires=SystemClock.elapsedRealtime()+180000;
    }
    SSLServerSocket listen(InetAddress address) throws IOException {
        if(!(address instanceof Inet4Address) || !address.isSiteLocalAddress())throw new IOException();
        SSLServerSocket socket=(SSLServerSocket)tls.getServerSocketFactory().createServerSocket();
        try{
            socket.setEnabledProtocols(new String[]{"TLSv1.2","TLSv1.3"});
            socket.setReuseAddress(true);
            socket.bind(new InetSocketAddress(address,38567),4);
            ip=address;
            return socket;
        }catch(IOException|RuntimeException error){
            try{socket.close();}catch(IOException ignored){}
            throw error;
        }
    }
    String description(){
        String s="本机 "+ip.getHostAddress()+"\n指纹 "+pin.substring(0,16)+"\n";
        if(prefs.contains("host"))return s+"投屏已配对。首次切换请留在本页，等电脑提示核对成功后再回桌面。";
        return s+(valid()?"配对码 "+code+"（仅限本机输入，三分钟内有效）":"配对已过期，请停止后重新开始。")+handshake;
    }
    private boolean valid(){return attempts<5 && SystemClock.elapsedRealtime()<expires;}
    private static String hash(byte[] data) throws Exception {
        StringBuilder hex=new StringBuilder();
        for(byte b:MessageDigest.getInstance("SHA-256").digest(data))hex.append(String.format(Locale.US,"%02x",b&255));
        return hex.toString();
    }
    private static byte[] bytes(String s){return s.getBytes(StandardCharsets.UTF_8);}
    private static boolean equal(String a,String b){return MessageDigest.isEqual(bytes(a),bytes(b));}
    private byte[] board(String addr) throws Exception {
        boolean bonded=false,mouse=false,keys=false,back=false,home=false,pause=false;
        BluetoothAdapter adapter=service.getSystemService(BluetoothManager.class).getAdapter();
        for(BluetoothDevice d:adapter.getBondedDevices())if(addr.equalsIgnoreCase(d.getAddress()))bonded=true;
        if(bonded)for(int id:InputDevice.getDeviceIds()){
            InputDevice d=InputDevice.getDevice(id);
            if(d==null || d.isVirtual() || !d.getName().matches("PhoneFlow Bench Pointer( Mouse| Keyboard| Consumer Control)?"))continue;
            mouse|=d.supportsSource(InputDevice.SOURCE_MOUSE);
            keys|=d.supportsSource(InputDevice.SOURCE_KEYBOARD);
            boolean[] supported=d.hasKeys(KeyEvent.KEYCODE_BACK,KeyEvent.KEYCODE_HOME,KeyEvent.KEYCODE_MEDIA_PAUSE);
            back|=supported[0];home|=supported[1];pause|=supported[2];
        }
        JSONObject info=new JSONObject().put("bonded",bonded).put("mouse",mouse).put("keys",keys)
            .put("KEY_BACK",back).put("KEY_HOMEPAGE",home).put("KEY_PAUSECD",pause);
        Main.proof(info);
        return bytes(info.toString());
    }
    private byte[] respond(String line) throws Exception {
        if(!service.sharing())throw new IOException();
        String[] args=line.split(" ",-1);
        if(!prefs.contains("host")){
            if(!valid()||args.length!=3||!"PAIR".equals(args[0]))throw new IOException();
            attempts++;
            if(!equal(code,args[1])||!args[2].matches("[0-9a-f]{64}"))throw new IOException();
            synchronized(Share.class){
                if(service.revoked || Share.live!=service || prefs.contains("host") ||
                    !prefs.edit().putString("host",hash(bytes(args[2]))).commit())throw new IOException();
            }
            return bytes("OK");
        }
        if(args.length<2 || !equal(prefs.getString("host",""),hash(bytes(args[0]))))throw new IOException();
        Reader r=Reader.live;
        if(args.length==2&&"STATE".equals(args[1])){
            ViewerFrames frames=service.frames;
            int[] c=frames.counts();
            JSONObject info=new JSONObject().put("version",1).put("requests",c[0]).put("delivered",c[1])
                .put("retries",c[2]).put("recovered",c[3]).put("at",c[4])
                .put("failure",frames.failure()).put("retry",frames.retry());
            return bytes(r.state().put("cast_health",service.health()).put("frame_health",info).toString());
        }
        if(args.length==2&&"LOCK".equals(args[1]))return bytes(r.lockStatus().toString());
        if(args.length==4 && "HOVER".equals(args[1]) && args[3].matches("0|[1-9][0-9]{0,14}"))
            return bytes(r.mouse(args[2],Long.parseLong(args[3])).toString());
        if(args.length==3){
            if("BOARD".equals(args[1]) && args[2].matches("(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}"))return board(args[2]);
            if("SHEET".equals(args[1]))return service.frames.read(()->r.sheetFrame(args[2],service));
            if("PNG".equals(args[1]))return service.frames.read(()->r.read(args[2],true,service));
            if("TREE".equals(args[1]))return r.read(args[2],false,service);
        }
        throw new IOException();
    }
    void accept(SSLSocket socket) throws Exception {
        Reader expected=Reader.live;
        if(expected==null || !service.sharing())throw new IOException();
        try{
            socket.startHandshake();
            handshake="";
        }catch(IOException failed){
            handshake="\n安全连接未建立，请检查电脑连接。配对码尚未验证。";
            throw failed;
        }
        InputStream in=new BufferedInputStream(socket.getInputStream());
        DataOutputStream out=new DataOutputStream(socket.getOutputStream());
        StringBuilder line=new StringBuilder();
        for(;;){
            int ch=in.read();if(ch==10)break;
            if(ch<32||ch>126||line.length()>=180)throw new IOException();
            line.append((char)ch);
        }
        byte[] reply;
        try{reply=respond(line.toString());}catch(Exception rejected){reply=new byte[0];}
        if(!service.sharing() || expected!=Reader.live || reply.length>16000000)throw new IOException();
        out.writeInt(reply.length);out.write(reply);out.flush();
    }
}
