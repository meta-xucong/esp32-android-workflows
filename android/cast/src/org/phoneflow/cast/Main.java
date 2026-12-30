package org.phoneflow.cast;

import android.app.*;
import android.content.*;
import android.media.projection.*;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.widget.*;
import android.graphics.Color;
import java.util.*;

public final class Main extends Activity {
    private static boolean front;
    private static int motions,x=-1,y=-1;
    private static synchronized void focused(boolean shown){
        front=shown;x=y=-1;
    }
    static synchronized void proof(org.json.JSONObject info) throws org.json.JSONException {
        info.put("hover",front?motions:-1);
        if(front){
            info.put("hover_x",x);
            info.put("hover_y",y);
        }
    }
    @Override public void onWindowFocusChanged(boolean hasFocus){
        super.onWindowFocusChanged(hasFocus);
        focused(hasFocus);
    }
    @Override public boolean dispatchGenericMotionEvent(MotionEvent ev){
        InputDevice dev=ev.getDevice();
        if(Share.live!=null && dev!=null && !dev.isVirtual() &&
            ev.isFromSource(InputDevice.SOURCE_MOUSE) && ev.getActionMasked()==MotionEvent.ACTION_HOVER_MOVE &&
            dev.getName().matches("PhoneFlow Bench Pointer( Mouse)?")){
            synchronized(Main.class){
                if(front){
                    x=Math.round(ev.getRawX());y=Math.round(ev.getRawY());motions++;
                }
            }
        }
        return super.dispatchGenericMotionEvent(ev);
    }
    private TextView status;
    private String powerHint="";
    private final CheckBox[] apps=new CheckBox[Reader.APPS.length];
    private Button request,info,notifications,observe,reconnect;
    private boolean exercise;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final Runnable refresh=new Runnable(){ public void run(){
        render();
        ui.postDelayed(this,800);
    }};
    private int selected(){
        int mask=0;
        for(int i=0;i<apps.length;i++)if(apps[i].isChecked())mask|=1<<i;
        return mask;
    }
    private void render(){
        Share s=Share.live;
        boolean reader=Reader.live!=null;
        ViewerAccess access=Share.access(this);
        boolean runtime=!access.phone || !access.nearby;
        observe.setVisibility(!reader?View.VISIBLE:View.GONE);
        request.setVisibility(runtime?View.VISIBLE:View.GONE);
        info.setVisibility(!access.granted()?View.VISIBLE:View.GONE);
        notifications.setVisibility(!access.notifications?View.VISIBLE:View.GONE);
        reconnect.setVisibility(s!=null && s.canRetry()?View.VISIBLE:View.GONE);
        String next=access.next(reader,selected());
        String message=(reader?"只读观察已启用\n":"")+
            (s!=null?s.description():next.isEmpty()?"可以开始投屏。请点下方「开始本次投屏」。":next);
        if(s==null){
            String prior=ViewerRecovery.explain(Share.last(this));
            if(!prior.isEmpty())message+="\n"+prior;
        }
        // Do not produce a new accessibility content-change event every
        // 800 ms while the visible text has not changed.
        if(!powerHint.isEmpty())message+="\n"+powerHint;
        if(!message.contentEquals(status.getText()))status.setText(message);
    }
    private int dp(int v){return Math.round(v*getResources().getDisplayMetrics().density);}
    private TextView text(LinearLayout box,String label,int size){
        TextView v=new TextView(this);
        v.setTextSize(size);v.setText(label);v.setTextColor(Color.rgb(22,41,55));
        v.setPadding(0,dp(10),0,dp(10));box.addView(v);
        return v;
    }
    private Button button(LinearLayout box,String label,View.OnClickListener action){
        Button b=new Button(this);b.setText(label);b.setAllCaps(false);b.setOnClickListener(action);
        box.addView(b,-1,-2);return b;
    }
    private void settings(Intent intent,String fallback){
        try{startActivity(intent);}
        catch(ActivityNotFoundException|SecurityException unavailable){
            Toast.makeText(this,fallback,Toast.LENGTH_LONG).show();
        }
    }
    private void permissions(){
        ArrayList<String> needed=new ArrayList<>();
        ViewerAccess access=Share.access(this);
        if(!access.phone)needed.add(android.Manifest.permission.READ_PHONE_STATE);
        if(!access.nearby)needed.add(android.Manifest.permission.BLUETOOTH_CONNECT);
        if(Build.VERSION.SDK_INT>=33 && !access.notifications)needed.add(android.Manifest.permission.POST_NOTIFICATIONS);
        if(!needed.isEmpty())requestPermissions(needed.toArray(new String[0]),4);
    }
    @Override public void onCreate(Bundle b){
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        ScrollView scroll=new ScrollView(this);LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);box.setPadding(dp(22),dp(42),dp(22),dp(48));
        scroll.addView(box);setContentView(scroll);
        String title="PhoneFlow 本地投屏";
        try{title+=" "+getPackageManager().getPackageInfo(getPackageName(),0).versionName;}
        catch(android.content.pm.PackageManager.NameNotFoundException ignored){}
        text(box,title,24);
        text(box,"只向配对电脑提供所选应用的画面和界面文字，可能含私信。桌面只提供启动控件。系统授权和设置页不传画面或文字。手机本机核对请求来源和类型，识别相机请求时可提供普通拒绝按钮的位置。ESP32 可尝试返回，只有单独授权后才能选普通拒绝，不点允许或永久拒绝。请使用自己的测试手机和可信局域网。",15);
        status=text(box,"正在读取状态",17);
        reconnect=button(box,"重新连接电脑",v->{Share s=Share.live;if(s!=null)s.reconnect();});
        observe=button(box,"开启 PhoneFlow 只读观察",v->settings(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS),
            "请到系统设置的无障碍页面开启 PhoneFlow 只读观察"));
        request=button(box,"申请缺少的权限",v->permissions());
        notifications=button(box,"打开通知设置",v->settings(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()),"请在应用信息中打开通知"));
        info=button(box,"打开应用信息",v->settings(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            android.net.Uri.parse("package:"+getPackageName())),"请长按 PhoneFlow 图标，选择应用信息"));
        final String[] names={"小红书","抖音","微信"};
        for(int i=0;i<names.length;i++){
            apps[i]=new CheckBox(this);apps[i].setText(names[i]);box.addView(apps[i]);
        }
        CheckBox stay=new CheckBox(this);stay.setText("本次投屏期间保持亮屏（耗电，仅建议测试机使用）");box.addView(stay);
        CheckBox trial=new CheckBox(this);
        if(Reader.exerciseClass()!=null){
            trial.setText("本次测试弹窗（仅测试机）\n从桌面打开所选应用，首次显示本机推广，第二次显示自绘卡片。触屏即停。");
            trial.setSaveEnabled(false);
            box.addView(trial);
        }
        text(box,"仅勾选本次允许的应用。系统弹窗请选择整个屏幕。首次连接时在电脑本地输入本页配对信息。请勿把配对信息发给别人。",14);
        button(box,"开始本次投屏",v->{
            if(Share.live!=null){
                Toast.makeText(this,"已在投屏。更换共享范围前请先停止投屏。",Toast.LENGTH_LONG).show();return;
            }
            int mask=selected();
            String next=Share.access(this).next(Reader.live!=null,mask);
            if(!next.isEmpty()){
                render();scroll.smoothScrollTo(0,0);
                Toast.makeText(this,next,Toast.LENGTH_LONG).show();return;
            }
            getSharedPreferences("view",0).edit().putInt("mask",mask).putBoolean("stay",stay.isChecked()).apply();
            exercise=trial.isChecked() && (mask&3)!=0;
            trial.setChecked(false);
            startActivityForResult(getSystemService(MediaProjectionManager.class).createScreenCaptureIntent(),11);
        });
        button(box,"停止投屏",v->{Share s=Share.live;if(s!=null)s.finish("manual");});
        button(box,"停止并移除已配对电脑",v->{
            synchronized(Share.class){
                if(Share.live!=null)Share.live.finish("manual");
                getSharedPreferences("view",0).edit().remove("host").commit();
            }
        });
        text(box,"若切换到其他应用后投屏经常停止，可在应用信息的电池设置中允许本应用在后台运行。部分手机在系统设置的「电池」下管理后台耗电。只需更改本应用，可能增加耗电。",14);
        button(box,"查看本应用的后台设置",v->settings(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            android.net.Uri.parse("package:"+getPackageName())),"请长按 PhoneFlow 图标，查看应用信息中的电池设置"));
        button(box,"查看系统电池优化列表",v->settings(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS),
            "可在系统电池设置中查看本应用的后台耗电管理"));
        text(box,"配对和校准请留在本页。定位时会短暂显示蓝色提示，仅报告蓝牙鼠标位置，触摸可暂停。只有 ESP32 能点击。可在通知栏停止。锁屏时不传密码、画面或通知内容。",14);
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request==11 && result==RESULT_OK && data!=null && Share.live==null)
            startForegroundService(new Intent(this,Share.class).putExtra("permit",data).putExtra("exercise",exercise));
        exercise=false;
    }
    @Override public void onResume(){
        super.onResume();
        Share s=Share.live;
        if(s!=null)s.readPower();
        powerHint="";
        try{powerHint=ViewerRecovery.powerHint(getSystemService(ActivityManager.class).isBackgroundRestricted(),
                                               getSystemService(PowerManager.class).isPowerSaveMode());}
        catch(RuntimeException ignored){}
        ui.post(refresh);
    }
    @Override public void onPause(){focused(false);ui.removeCallbacks(refresh);super.onPause();}
}
