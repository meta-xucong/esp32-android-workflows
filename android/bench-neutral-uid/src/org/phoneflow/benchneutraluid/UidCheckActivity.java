package org.phoneflow.benchneutraluid;

import android.app.Activity;
import android.content.pm.ProviderInfo;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Process;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Exactly one ordinary-UID, read-only access attempt to the dedicated test provider. */
public final class UidCheckActivity extends Activity {
    private static final String PACKAGE = "org.phoneflow.benchneutral";
    private static final String AUTHORITY = PACKAGE + ".state";
    private static final String URI = "content://" + AUTHORITY + "/state";
    private boolean started;
    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL); layout.setPadding(32,32,32,32);
        TextView label=new TextView(this);label.setText("PhoneFlow Neutral UID Check — only the lab provider");
        TextView result=new TextView(this); result.setText("PF-UID WAITING");
        Button check=new Button(this); check.setText("Check access once");
        check.setOnClickListener(view -> {
            if (started) return;
            started=true; check.setEnabled(false); result.setText("PF-UID RUNNING");
            new Thread(() -> {
                final String status=checkOnce();
                runOnUiThread(() -> { if (!isFinishing() && !isDestroyed()) result.setText("PF-UID "+status); });
            },"neutral-provider-test").start();
        });
        layout.addView(label);layout.addView(check);layout.addView(result);setContentView(layout);
    }
    private String checkOnce() {
        // A shell/root/other privileged process cannot claim an ordinary app result.
        if (!Process.isApplicationUid(Process.myUid()) || Process.isIsolated() || checkSelfPermission("android.permission.DUMP") == android.content.pm.PackageManager.PERMISSION_GRANTED)
            return "INVALID_UID_OR_PERMISSION";
        final ProviderInfo p;
        try { p=getPackageManager().resolveContentProvider(AUTHORITY,0); }
        catch(RuntimeException failure) { return "PROVIDER_LOOKUP_FAILED"; }
        if(p==null) return "PROVIDER_NOT_FOUND";
        if(!PACKAGE.equals(p.packageName)||!AUTHORITY.equals(p.authority)||p.applicationInfo==null
                || p.applicationInfo.uid==Process.myUid() || !p.exported
                || !(PACKAGE+".NeutralStateProvider").equals(p.name)
                || !"android.permission.DUMP".equals(p.readPermission)) return "PROVIDER_IDENTITY_MISMATCH";
        // Query only one fixed URI, with no selection or data extraction. A cursor
        // (even empty/null) returned without exception is unexpected permission admission.
        try(Cursor ignored=getContentResolver().query(Uri.parse(URI),null,null,null,null)) {
            return "UNEXPECTED_SUCCESS";
        } catch(SecurityException denial) {
            return "SECURITY_EXCEPTION";
        } catch(RuntimeException failure) {
            return "OTHER_FAILURE";
        }
    }
}
