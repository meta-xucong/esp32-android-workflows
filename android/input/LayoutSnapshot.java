package org.phoneflow.input;

import android.app.UiAutomation;
import android.graphics.Rect;
import android.view.accessibility.AccessibilityNodeInfo;
import android.util.Xml;
import com.android.uiautomator.testrunner.UiAutomatorTestCase;
import org.xmlpull.v1.XmlSerializer;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.StringWriter;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/** Read-only bounded snapshot for a continuously animated social UI. */
@SuppressWarnings("deprecation")
public final class LayoutSnapshot extends UiAutomatorTestCase {
    private static Object bridge(Object device) throws Exception {
        for (Method m : device.getClass().getDeclaredMethods()) {
            if (m.getParameterTypes().length == 0 && m.getReturnType().getSimpleName().endsWith("AutomatorBridge")) {
                m.setAccessible(true);
                return m.invoke(device);
            }
        }
        throw new IllegalStateException("bridge unavailable");
    }
    private static UiAutomation automation(Object bridge) throws Exception {
        for (Class<?> type = bridge.getClass(); type != null; type = type.getSuperclass()) {
            for (Method m : type.getDeclaredMethods()) {
                if (m.getParameterTypes().length == 0 && UiAutomation.class.isAssignableFrom(m.getReturnType())) {
                    m.setAccessible(true);
                    return (UiAutomation) m.invoke(bridge);
                }
            }
            for (Field f : type.getDeclaredFields()) {
                if (UiAutomation.class.isAssignableFrom(f.getType())) {
                    f.setAccessible(true);
                    return (UiAutomation) f.get(bridge);
                }
            }
        }
        throw new IllegalStateException("automation unavailable");
    }
    private static String clean(CharSequence s) {
        if (s == null) return "";
        StringBuilder out = new StringBuilder();
        for (int index = 0; index < s.length();) {
            int c = Character.codePointAt(s, index);
            index += Character.charCount(c);
            if (c == 9 || c == 10 || c == 13 || c >= 32 && c <= 0xd7ff || c >= 0xe000 && c <= 0xfffd || c >= 0x10000 && c <= 0x10ffff) out.appendCodePoint(c);
        }
        return out.toString();
    }
    private static void attr(XmlSerializer x,String k,Object v) throws Exception { x.attribute(null,k,clean(v==null?null:v.toString())); }
    private int seen;
    private void emit(XmlSerializer x,AccessibilityNodeInfo n,String expected,int depth,int index,Rect display) throws Exception {
        if (n == null || !n.isVisibleToUser() || n.isPassword() || !expected.contentEquals(n.getPackageName())) return;
        if (depth > 60 || ++seen > 1800) throw new IllegalStateException("snapshot limit");
        Rect b = new Rect();n.getBoundsInScreen(b);
        if (!b.intersect(display)) return;
        x.startTag(null,"node");
        attr(x,"index",index);attr(x,"text",n.getText());attr(x,"resource-id",n.getViewIdResourceName());attr(x,"class",n.getClassName());attr(x,"package",n.getPackageName());attr(x,"content-desc",n.getContentDescription());attr(x,"checkable",n.isCheckable());attr(x,"checked",n.isChecked());attr(x,"clickable",n.isClickable());attr(x,"enabled",n.isEnabled());attr(x,"focusable",n.isFocusable());attr(x,"focused",n.isFocused());attr(x,"scrollable",n.isScrollable());attr(x,"long-clickable",n.isLongClickable());attr(x,"password",false);attr(x,"selected",n.isSelected());attr(x,"bounds","["+b.left+","+b.top+"]["+b.right+","+b.bottom+"]");
        if (n.isEditable() && android.os.Build.VERSION.SDK_INT >= 26) {
            attr(x,"showing-hint-text",n.isShowingHintText());
            attr(x,"hint",n.getHintText());
        }
        for (int i = 0; i < n.getChildCount(); i++) {
            AccessibilityNodeInfo c = n.getChild(i);
            if (c != null) { try { emit(x,c,expected,depth+1,i,display); } finally { c.recycle(); } }
        }
        x.endTag(null,"node");
    }
    public void testRead() throws Exception {
        String expected=new BufferedReader(new InputStreamReader(System.in,"UTF-8")).readLine();
        assertTrue("app", "com.ss.android.ugc.aweme".equals(expected) || "com.xingin.xhs".equals(expected));
        UiAutomation ua=automation(bridge(getUiDevice()));
        AccessibilityNodeInfo root=null;
        for (int i=0;i<12 && root==null;i++) { root=ua.getRootInActiveWindow(); if (root==null) android.os.SystemClock.sleep(120); }
        assertNotNull("root",root);
        try {
            assertTrue("package",expected.contentEquals(root.getPackageName()));
            StringWriter data=new StringWriter();XmlSerializer x=Xml.newSerializer();x.setOutput(data);
            x.startDocument("UTF-8",true);x.startTag(null,"hierarchy");Rect display=new Rect();root.getBoundsInScreen(display);
            assertTrue("portrait",display.width()>0 && display.height()>display.width());attr(x,"rotation",0);
            emit(x,root,expected,0,0,display);
            x.endTag(null,"hierarchy");x.endDocument();x.flush();
            assertTrue("nonempty",seen>1);
            System.out.println(data.toString());
        } finally { root.recycle(); }
    }
}
