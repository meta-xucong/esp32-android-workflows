package org.phoneflow.benchblescan;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.*;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.location.LocationManager;
import android.os.*;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.Collections;
import java.util.List;
import java.util.UUID;

public final class ScanActivity extends Activity {
    private static final int REQUEST = 17;
    private static final long WINDOW = 180000;
    private static final long BOND_TIMEOUT = 45000;
    private static final ParcelUuid HID = new ParcelUuid(UUID.fromString("00001812-0000-1000-8000-00805f9b34fb"));
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ScanEvidence evidence = new ScanEvidence(TargetConfig.ADDRESS);
    private final PairGate gate = new PairGate();
    private TextView text; private Button pair;
    private BluetoothLeScanner scanner;
    private ScanCallback callback;
    private BluetoothDevice exactDevice;
    private boolean active, resumed, attempted, permissionRequested, registered, bondPending;
    private String state="BOOT";
    private final Runnable freshness=()->render();
    private final BroadcastReceiver bondReceiver = new BroadcastReceiver(){
        @Override public void onReceive(Context context,Intent intent){
            if(!bondPending || !BluetoothDevice.ACTION_BOND_STATE_CHANGED.equals(intent.getAction()))return;
            BluetoothDevice candidate=intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
            if(candidate==null || !evidence.eligible(candidate.getAddress()))return;
            // The broadcast is only a wake signal. Read the current public bond state.
            readBondState();
        }
    };
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        LinearLayout layout=new LinearLayout(this);layout.setOrientation(LinearLayout.VERTICAL);layout.setPadding(24,40,24,24);
        text = new TextView(this); text.setTextSize(20);layout.addView(text);
        pair=new Button(this);pair.setText("配对本实验设备");pair.setContentDescription("Pair exact test peripheral");pair.setEnabled(false);
        pair.setOnClickListener(v->requestPair());
        layout.addView(pair);setContentView(layout); render();
        registerReceiver(bondReceiver,new IntentFilter(BluetoothDevice.ACTION_BOND_STATE_CHANGED));registered=true;
    }
    @Override protected void onResume() { super.onResume(); resumed=true; if(bondPending)readBondState();else begin(); }
    @Override protected void onPause() { resumed=false;gate.invalidate(); if(active)stop("PAUSED"); render();super.onPause(); }
    @Override protected void onDestroy() {
        if(active)stop("CLOSED");handler.removeCallbacksAndMessages(null);gate.invalidate();
        if(registered){unregisterReceiver(bondReceiver);registered=false;}
        super.onDestroy();
    }
    private void render() {
        if(text!=null) text.setText("PF-BLE-SCAN\n"+state+"\npackets="+evidence.packets+" named="+evidence.names+" hid="+evidence.hid+" legacy="+evidence.legacy+" connectable="+evidence.connectable+"\nAndroid reports a merged scan record; packet type unavailable.\nUser-only standard pairing; no HID input.");
        if(pair!=null)pair.setEnabled(active&&resumed&&gate.eligible(SystemClock.elapsedRealtimeNanos())&&!bondPending);
    }
    private void begin() {
        if(!resumed || attempted || active) return;
        if(Build.VERSION.SDK_INT!=29){ state="UNSUPPORTED_API"; attempted=true; render(); return; }
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED) {
            if(!permissionRequested){ permissionRequested=true; state="PERMISSION_REQUIRED"; render(); requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION},REQUEST); }
            return;
        }
        if(!getSystemService(LocationManager.class).isLocationEnabled()){state="LOCATION_OFF"; attempted=true;render();return;}
        BluetoothAdapter adapter=getSystemService(BluetoothManager.class).getAdapter();
        if(adapter==null || !adapter.isEnabled() || (scanner=adapter.getBluetoothLeScanner())==null) { state="BLUETOOTH_UNAVAILABLE";attempted=true;render();return; }
        attempted=true;
        callback=new ScanCallback(){
            @Override public void onScanResult(int type, ScanResult result) {
                if(result==null)return;
                handler.post(()->accept(result,this));
            }
            @Override public void onBatchScanResults(List<ScanResult> results) {
                if(results==null)return;
                for(ScanResult result:results) if(result!=null)handler.post(()->accept(result,this));
            }
            @Override public void onScanFailed(int code) {handler.post(()->{if(callback==this && active)stop("FAILED_"+code);});}
        };
        try {
            ScanFilter filter=new ScanFilter.Builder().setDeviceAddress(TargetConfig.ADDRESS).build();
            ScanSettings settings=new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
              .setCallbackType(ScanSettings.CALLBACK_TYPE_ALL_MATCHES).setReportDelay(0).build();
            active=true;scanner.startScan(Collections.singletonList(filter),settings,callback);
            state="SCAN_REQUESTED";render();handler.postDelayed(()->stop("TIME_LIMIT"),WINDOW);
        }catch(RuntimeException ex){ stop("START_REJECTED"); }
    }
    @Override public void onRequestPermissionsResult(int code,String[] permissions,int[] grants){
        super.onRequestPermissionsResult(code,permissions,grants);
        if(code!=REQUEST)return;
        if(grants.length==1&&grants[0]==PackageManager.PERMISSION_GRANTED){begin();}
        else{attempted=true;state="PERMISSION_DENIED";render();}
    }
    private void accept(ScanResult result,ScanCallback origin){
        if(!active || !resumed || callback!=origin || result.getDevice()==null)return;
        String address=result.getDevice().getAddress();
        if(!evidence.eligible(address))return;
        ScanRecord record=result.getScanRecord();
        if(record==null)return;
        List<ParcelUuid> services=record.getServiceUuids();
        boolean hid=services!=null&&services.contains(HID);
        if(evidence.add(address,record.getDeviceName(),hid,result.isLegacy(),result.isConnectable())) {
            state="TARGET_SEEN";
            if(gate.mark(true,"PhoneFlow Bench Pointer".equals(record.getDeviceName()),hid,result.isConnectable(),result.getTimestampNanos(),SystemClock.elapsedRealtimeNanos())){
                exactDevice=result.getDevice();
                handler.removeCallbacks(freshness);handler.postDelayed(freshness,2001);
            }
            render();
        }
    }
    private void requestPair(){
        // Only this explicit local button may request bonding, never an Intent or scan callback.
        if(!active||!resumed||!hasWindowFocus()||exactDevice==null||!evidence.eligible(exactDevice.getAddress())||
            !gate.consume(SystemClock.elapsedRealtimeNanos())){render();return;}
        if(!stop("PAIR_BUTTON_CONSUMED"))return;
        try {
            if(exactDevice.getBondState()!=BluetoothDevice.BOND_NONE){state="EXISTING_OR_IN_PROGRESS";render();return;}
            bondPending=true;
            boolean initiated=exactDevice.createBond();
            if(!initiated){bondPending=false;state="BOND_START_REJECTED";render();return;}
            state="BOND_REQUESTED";render();
            handler.postDelayed(()->{if(bondPending){bondPending=false;state="BOND_RESULT_UNKNOWN_TIMEOUT";render();}},BOND_TIMEOUT);
        }catch(RuntimeException ex){bondPending=false;state="BOND_REQUEST_ERROR";render();}
    }
    private void readBondState(){
        if(!bondPending||exactDevice==null)return;
        try {
            int stateNow=exactDevice.getBondState();
            if(stateNow==BluetoothDevice.BOND_BONDING){state="BONDING";render();return;}
            // BOND_NONE can be observed before the async request transitions; only
            // a system event or terminal expiry can settle it. In any event do not retry.
            if(stateNow==BluetoothDevice.BOND_BONDED){bondPending=false;state="BONDED_SYSTEM";render();}
            else {state="BOND_NOT_CONFIRMED";render();}
        }catch(RuntimeException ex){bondPending=false;state="BOND_READ_ERROR";render();}
    }
    private boolean stop(String why){
        if(!active)return false;
        active=false;gate.invalidate();
        handler.removeCallbacksAndMessages(null);
        boolean clean=true;
        try{scanner.stopScan(callback);}catch(RuntimeException ignored){why=why+"_STOP_ERROR";clean=false;}
        state=why; render();return clean;
    }
}
