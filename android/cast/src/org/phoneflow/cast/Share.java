package org.phoneflow.cast;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.graphics.*;
import android.hardware.display.*;
import android.media.*;
import android.media.projection.*;
import android.os.*;
import android.net.*;
import android.view.*;
import android.widget.Toast;
import java.io.*;
import java.net.*;
import java.nio.ByteBuffer;
import java.util.concurrent.*;
import javax.net.ssl.*;

public final class Share extends Service {
    static volatile Share live;
    volatile boolean revoked;
    private volatile SSLServerSocket server;
    private volatile Socket active;
    private volatile Endpoint endpoint;
    private volatile boolean waiting;
    private volatile Reader observer;
    private final ViewerRecovery recovery=new ViewerRecovery();
    private final Runnable retry=this::startListening;
    private final Runnable readerExpired=()->finish("reader");
    private long began;
    private String previous="",ending="";
    private volatile boolean pressure;
    private Thread.UncaughtExceptionHandler parentHandler,crashHandler;
    private volatile Boolean restricted,saving,exempt;
    private volatile int observerReturns;
    private boolean destroyed;
    private ConnectivityManager.NetworkCallback pending;
    private volatile boolean visible=true;
    private MediaProjection capture;
    private volatile VirtualDisplay screen;
    final ViewerFrames frames=new ViewerFrames();
    private Point bufferSize;
    private int bufferDpi;
    private volatile Point extent;
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService worker=Executors.newSingleThreadExecutor();

    static ViewerAccess access(Context c){
        return new ViewerAccess(Build.VERSION.SDK_INT,
            c.checkSelfPermission(android.Manifest.permission.READ_PHONE_STATE)==0,
            Build.VERSION.SDK_INT>=31 && c.checkSelfPermission(android.Manifest.permission.BLUETOOTH_CONNECT)==0,
            c.getSystemService(NotificationManager.class).areNotificationsEnabled());
    }
    static boolean permissions(Context c){return access(c).granted();}
    static String last(Context c){
        return ViewerRecovery.previous(c.getSharedPreferences("view",0).getString("last_session",""));
    }
    private void note(String reason){
        // Only a lifecycle code, even when the process vanishes without onDestroy.
        getSharedPreferences("view",0).edit().putString("last_session",reason).commit();
    }
    private void watchProcess(){
        parentHandler=Thread.getDefaultUncaughtExceptionHandler();
        if(parentHandler==null)return;
        crashHandler=(thread,error)->{
            // Never store the exception, a stack trace, a screen or the thread name.
            try{if(live==this && !revoked)note(ViewerRecovery.crashCode(error));}
            catch(Throwable ignored){}
            finally{parentHandler.uncaughtException(thread,error);}
        };
        Thread.setDefaultUncaughtExceptionHandler(crashHandler);
    }
    @Override public void onTrimMemory(int level){
        super.onTrimMemory(level);
        if(level==TRIM_MEMORY_RUNNING_LOW || level==TRIM_MEMORY_RUNNING_CRITICAL ||
                level==TRIM_MEMORY_COMPLETE)lowMemorySignal();
    }
    @Override public void onLowMemory(){super.onLowMemory();lowMemorySignal();}
    private void lowMemorySignal(){
        if(live!=this || revoked || pressure)return;
        pressure=true;
        note("pressure");
    }
    void readPower(){
        restricted=saving=exempt=null;
        try{
            restricted=getSystemService(ActivityManager.class).isBackgroundRestricted();
            PowerManager pm=getSystemService(PowerManager.class);
            saving=pm.isPowerSaveMode();
            exempt=pm.isIgnoringBatteryOptimizations(getPackageName());
        }catch(RuntimeException ignored){}
    }
    boolean sharing(){return live==this && !revoked && observer!=null && Reader.live==observer && !recovery.blocked();}
    boolean canRetry(){return waiting && sharing();}
    org.json.JSONObject health() throws org.json.JSONException {
        return new org.json.JSONObject().put("version",8).put("network_blocks",recovery.blocks()).put("sdk",Build.VERSION.SDK_INT)
            .put("memory_warning",pressure).put("background_restricted",restricted)
            .put("power_saving",saving).put("battery_exempt",exempt)
            .put("seconds",(SystemClock.elapsedRealtime()-began)/1000)
            .put("bindings",recovery.bindings()).put("reader_returns",observerReturns)
            .put("previous_stop",previous).put("stay",getSharedPreferences("view",0).getBoolean("stay",false));
    }
    String description(){
        if(revoked)return "正在停止投屏…";
        if(observer==null)return "只读观察断开，已暂停共享，正在等待系统恢复。";
        if(recovery.blocked())return "联网暂不可用，投屏授权仍在。请检查本应用的后台联网权限，网络恢复后会自动重连。";
        if(waiting)return "电脑暂时无法连接。请检查 Wi-Fi，或点「重新连接电脑」。原投屏授权仍在。";
        Endpoint e=endpoint;
        if(e==null)return "正在准备局域网连接…";
        return e.description()+(recovery.blocks()>0?"\n本次投屏曾被系统限制联网，现已恢复。":"");
    }
    @Override public IBinder onBind(Intent i){return null;}
    @Override public int onStartCommand(Intent intent,int flags,int id){
        if(intent==null || "STOP".equals(intent.getAction())){finish("manual");return START_NOT_STICKY;}
        if(live!=null)return START_NOT_STICKY;
        previous=last(this);
        began=SystemClock.elapsedRealtime();
        try{
            NotificationManager nm=getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("share","正在本地投屏",NotificationManager.IMPORTANCE_LOW));
            PendingIntent stop=PendingIntent.getService(this,0,new Intent(this,Share.class).setAction("STOP"),PendingIntent.FLAG_IMMUTABLE);
            PendingIntent panel=PendingIntent.getActivity(this,1,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE);
            Notification n=new Notification.Builder(this,"share").setSmallIcon(android.R.drawable.ic_menu_view)
                .setContentTitle("PhoneFlow 正在本地投屏").setContentText("只向配对电脑共享已选应用")
                .setOngoing(true).setContentIntent(panel).addAction(new Notification.Action.Builder(null,"停止投屏",stop).build()).build();
            startForeground(7,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
            Reader r=Reader.live;
            if(r==null||!permissions(this))throw new IOException();
            capture=getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK,
                (Intent)intent.getParcelableExtra("permit"));
            capture.registerCallback(new MediaProjection.Callback(){
                @Override public void onStop(){if(live==Share.this)finish("projection");}
                @Override public void onCapturedContentResize(int w,int h){extent=new Point(w,h);}
                @Override public void onCapturedContentVisibilityChanged(boolean show){visible=show;}
            },main);
            Point p=r.size();extent=p;
            bufferSize=new Point(p);
            bufferDpi=getResources().getDisplayMetrics().densityDpi;
            screen=capture.createVirtualDisplay("PhoneFlow",p.x,p.y,bufferDpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,null,null,main);
            if(screen==null)throw new IOException();
            note("active");
            live=this;observer=r;readPower();watchProcess();r.show(intent.getBooleanExtra("exercise",false));
            watchNetwork();
            startListening();
        }catch(Exception denied){finish("startup");}
        return START_NOT_STICKY;
    }
    void finish(String reason){
        if(destroyed || !ending.isEmpty())return;
        ending=reason;revoked=true;
        recovery.stop();main.removeCallbacks(retry);main.removeCallbacks(readerExpired);
        note(reason);
        String text=ViewerRecovery.explain(reason);
        if(!text.isEmpty())Toast.makeText(this,text,Toast.LENGTH_LONG).show();
        stopSelf();
    }
    private boolean readerEnabled(){
        try{
            android.view.accessibility.AccessibilityManager am=getSystemService(android.view.accessibility.AccessibilityManager.class);
            for(android.accessibilityservice.AccessibilityServiceInfo service:
                    am.getEnabledAccessibilityServiceList(android.accessibilityservice.AccessibilityServiceInfo.FEEDBACK_ALL_MASK)){
                ServiceInfo info=service.getResolveInfo().serviceInfo;
                if(getPackageName().equals(info.packageName) && Reader.class.getName().equals(info.name))return true;
            }
        }catch(RuntimeException ignored){}
        return false;
    }
    void readerGone(Reader old,boolean human){
        if(live!=this || revoked || old!=observer)return;
        observer=null;
        if(human || !readerEnabled()){finish("reader");return;}
        main.postDelayed(readerExpired,20000);
    }
    void readerBack(Reader next){
        if(live!=this || revoked || observer!=null || next!=Reader.live)return;
        if(!permissions(this) || !readerEnabled()){finish("reader");return;}
        main.removeCallbacks(readerExpired);
        try{
            // A rebind never starts another exercise or reuses old window identities.
            next.show(false);next.handback();observer=next;observerReturns++;
            reconnect();
        }catch(RuntimeException error){finish("reader");}
    }
    private InetAddress wifi() throws Exception {
        ConnectivityManager m=getSystemService(ConnectivityManager.class);
        Network nw=m.getActiveNetwork();
        NetworkCapabilities cap=m.getNetworkCapabilities(nw);
        if(cap==null||!cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)||
                !cap.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN))throw new IOException();
        for(LinkAddress a:m.getLinkProperties(nw).getLinkAddresses()){
            InetAddress ip=a.getAddress();
            if(ip instanceof Inet4Address && ip.isSiteLocalAddress())return ip;
        }
        throw new IOException();
    }
    private void cancelWait(){
        if(pending!=null){
            try{getSystemService(ConnectivityManager.class).unregisterNetworkCallback(pending);}
            catch(RuntimeException ignored){}
            pending=null;
        }
    }
    private void watchNetwork(){
        pending=new ConnectivityManager.NetworkCallback(){
            @Override public void onAvailable(Network n){recovery.available(n);reconnect();}
            @Override public void onLost(Network n){recovery.lost(n);}
            @Override public void onBlockedStatusChanged(Network n,boolean blocked){
                if(!recovery.restriction(n,blocked))return;
                if(blocked)main.removeCallbacks(retry);
                else reconnect();
            }
            @Override public void onLinkPropertiesChanged(Network n,LinkProperties properties){reconnect();}
        };
        try{getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(pending,main);}
        catch(RuntimeException denied){pending=null;}
    }
    void reconnect(){
        if(!sharing() || !recovery.changed())return;
        main.removeCallbacks(retry);main.postDelayed(retry,300);
    }
    private void startListening(){
        if(!sharing() || !recovery.begin())return;
        worker.execute(this::serve);
    }
    private void retryLater(boolean stable){
        if(live!=this || revoked)return;
        waiting=true;
        int delay=recovery.failed(stable);
        if(delay>=0 && sharing())main.postDelayed(retry,delay);
    }
    private void serve(){
        long boundAt=0;
        try{
            if(!sharing())return;
            InetAddress ip=wifi();
            if(endpoint==null){
                try{endpoint=new Endpoint(this,ip);}
                catch(Exception identity){main.post(()->finish("identity"));return;}
            }
            Endpoint ep=endpoint;
            try(SSLServerSocket sock=ep.listen(ip)){
                server=sock;
                if(!sharing())return;
                sock.setSoTimeout(3000);
                boundAt=SystemClock.elapsedRealtime();
                main.post(()->{if(sharing()){recovery.bound();waiting=false;}});
                while(sharing()){
                    if(!permissions(this)){main.post(()->finish("permission"));return;}
                    if(!ip.equals(wifi()))return;
                    try{
                        ViewerSession.once(sock,client->{
                            active=client;
                            if(!sharing())return;
                            Runnable expire=()->close(client);
                            main.postDelayed(expire,6500);
                            try{ep.accept((SSLSocket)client);}
                            finally{main.removeCallbacks(expire);}
                        });
                    }finally{active=null;}
                }
            }
        }catch(Exception unavailable){
            // Broken Wi-Fi or a listener error does not invalidate MediaProjection.
        }finally{
            server=null;active=null;
            boolean stable=boundAt!=0 && SystemClock.elapsedRealtime()-boundAt>=30000;
            main.post(()->retryLater(stable));
        }
    }
    private static void pixels(Bitmap target,Image.Plane plane) throws IOException {
        if(plane.getPixelStride()!=4)throw new IOException();
        int w=target.getWidth(),h=target.getHeight();
        // Keep Bitmap's native byte order and premultiplication on both paths.
        class Rows implements ViewerPixels.Sink {
            Bitmap strip;
            Canvas canvas;
            final Paint paint=new Paint();
            public void copy(int top,int rows,ByteBuffer data){
                if(rows==h){target.copyPixelsFromBuffer(data);return;}
                if(canvas==null){
                    canvas=new Canvas(target);
                    paint.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SRC));
                }
                if(strip==null || strip.getHeight()!=rows){
                    if(strip!=null)strip.recycle();
                    strip=Bitmap.createBitmap(w,rows,Bitmap.Config.ARGB_8888);
                }
                strip.copyPixelsFromBuffer(data);
                canvas.drawBitmap(strip,0,top,paint);
            }
        }
        Rows rows=new Rows();
        try{ViewerPixels.transfer(plane.getBuffer(),plane.getRowStride(),w,h,rows);}
        finally{if(rows.strip!=null)rows.strip.recycle();}
    }
    private void captureBitmap(Point size,Bitmap target) throws Exception {
        VirtualDisplay v=screen;
        if(v==null || !visible || !size.equals(extent) || (long)size.x*size.y>9000000L)throw new IOException();
        // The producer has no surface between requests. Never return a stale
        // frame from a different app, or keep a continuously buffered video.
        frames.at(ViewerFrames.Stage.BUFFER);
        try(ImageReader reader=ImageReader.newInstance(size.x,size.y,PixelFormat.RGBA_8888,2)){
            CountDownLatch drawn=new CountDownLatch(1);
            reader.setOnImageAvailableListener(q->drawn.countDown(),main);
            int dpi=getResources().getDisplayMetrics().densityDpi;
            if(!size.equals(bufferSize) || dpi!=bufferDpi){
                v.resize(size.x,size.y,dpi);
                bufferSize=new Point(size);bufferDpi=dpi;
            }
            try{
                v.setSurface(reader.getSurface());
                boolean ready=drawn.await(1500,TimeUnit.MILLISECONDS);
                if(!sharing()||!visible||!size.equals(extent))throw frames.blocked(ViewerFrames.Stage.PROJECTION);
                if(!ready)throw frames.blocked(ViewerFrames.Stage.WAIT);
                try(Image image=reader.acquireLatestImage()){
                    if(image==null)throw frames.blocked(ViewerFrames.Stage.NO_IMAGE);
                    frames.at(ViewerFrames.Stage.COPY);
                    pixels(target,image.getPlanes()[0]);
                }
            }finally{
                try{v.setSurface(null);}
                catch(RuntimeException failed){frames.at(ViewerFrames.Stage.BUFFER);throw failed;}
            }
        }
    }
    byte[] frame(Point size,java.util.Set<Rect> masked) throws Exception {
        frames.at(ViewerFrames.Stage.PROJECTION);
        return ViewerPixels.read(()->encodeFrame(size,masked),()->{
            frames.at(ViewerFrames.Stage.MEMORY);main.post(this::lowMemorySignal);
        });
    }
    private byte[] encodeFrame(Point size,java.util.Set<Rect> masked) throws Exception {
        // Release the virtual display's producer buffers before allocating PNG output.
        if(!sharing() || !visible || !size.equals(extent) || size.x<1 || size.y<1 ||
                (long)size.x*size.y>9000000L)throw new IOException();
        Bitmap b=Bitmap.createBitmap(size.x,size.y,Bitmap.Config.ARGB_8888);
        try{
            captureBitmap(size,b);
            frames.at(ViewerFrames.Stage.PROJECTION);
            if(!sharing() || !visible || !size.equals(extent))throw new IOException();
            Canvas c=new Canvas(b);Paint p=new Paint();p.setColor(Color.BLACK);
            int bar=getResources().getIdentifier("status_bar_height","dimen","android");
            c.drawRect(0,0,size.x,bar==0?size.y/25:getResources().getDimensionPixelSize(bar),p);
            for(Rect r:masked)c.drawRect(r,p);
            boolean content=false;
            for(int y=size.y/8;y<7*size.y/8&&!content;y+=31)
                for(int x=10;x<size.x;x+=31)if((b.getPixel(x,y)&0xffffff)!=0){content=true;break;}
            if(!content)throw frames.blocked(ViewerFrames.Stage.BLACK);
            frames.at(ViewerFrames.Stage.ENCODE);
            ByteArrayOutputStream out=new ByteArrayOutputStream();
            if(!b.compress(Bitmap.CompressFormat.PNG,100,out))throw new IOException();
            return out.toByteArray();
        }finally{b.recycle();}
    }
    private static void close(Closeable s){
        if(s!=null)try{s.close();}catch(IOException ignored){}
    }
    @Override public void onDestroy(){
        destroyed=true;revoked=true;
        if(crashHandler!=null && Thread.getDefaultUncaughtExceptionHandler()==crashHandler)
            Thread.setDefaultUncaughtExceptionHandler(parentHandler);
        if(ending.isEmpty())note("system");
        recovery.stop();main.removeCallbacks(retry);main.removeCallbacks(readerExpired);
        if(live==this)live=null;
        cancelWait();
        close(server);close(active);worker.shutdownNow();endpoint=null;
        Reader r=observer;observer=null;
        if(r!=null)r.hide();
        if(screen!=null){screen.release();screen=null;}
        if(capture!=null){capture.stop();capture=null;}
        stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
}
