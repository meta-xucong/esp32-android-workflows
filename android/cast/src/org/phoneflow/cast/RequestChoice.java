package org.phoneflow.cast;

import java.util.Locale;

/** Local classification on an already proven system request. No text leaves this object. */
final class RequestChoice {
    /** Evidence from an app after the system window has gone. No app text,
     *  coordinates, or inferred Activity identity cross the viewer boundary. */
    static final class Notice {
        boolean cameraNotice,disabled,editable;
        void add(CharSequence value,boolean editor){
            editable|=editor;
            if(value==null || value.length()>180)return;
            String label=normalize(value.toString());
            cameraNotice|=label.matches("(?s).*(相机|摄像头|拍照|camera).*") &&
                          label.matches("(?s).*(权限|授权|允许|访问|permission|access|allow).*");
            disabled|=label.matches("(?s).*(未开|未启|没有|未获|未授权|无法|需要|启用|请开|去开|开启|设置|denied|disabled|enable|settings|turn on|not allowed).*");
        }
        boolean supported(){return !editable && cameraNotice && disabled;}
    }
    private final String app;
    private boolean owner,camera,other,allow,checked,unsafe;
    private int matches;
    private int[] candidate;
    private final java.util.List<int[]> alternatives=new java.util.ArrayList<>();

    RequestChoice(String label){app=normalize(label);}
    private static String normalize(String text){
        return text==null?"":text.trim().toLowerCase(Locale.ROOT).replace('’','\'');
    }
    void add(String text,String description,String id,boolean button,boolean selected,
             int l,int t,int r,int b){
        String label=normalize(text),desc=normalize(description);
        if(label.isEmpty())label=desc;
        checked|=selected;
        if(label.isEmpty())return;
        owner|=!app.isEmpty() && label.contains(app);
        camera|=label.matches("(?s).*(相机|摄像头|拍照|拍摄照片|拍摄相片|camera|take pictures).*");
        other|=label.matches("(?s).*(麦克风|位置信息|联系人|通讯录|读取存储|录制音频|microphone|contacts|location).*");
        // Exact, indivisible negative choice. Never use a prefix match.
        if(!button)return;
        int[] box={l,t,r,b};
        if(label.matches("禁止|拒绝|不允许|deny|don't allow|do not allow")){
            matches++;
            candidate=box;
            unsafe|=!desc.isEmpty() && !label.equals(desc) ||
                    normalize(id).matches(".*(always|never|again|forever|positive|grant|_allow_).*");
        }else{
            allow|=label.matches("允许|同意|仅在使用中允许|仅在使用该应用时允许|仅在使用此应用时允许|使用应用时允许|仅这一次|仅本次允许|allow|while using the app|only this time");
            alternatives.add(box);
        }
    }
    String reason(int width,int height){
        if(!owner)return "owner";
        if(!camera || other)return "category";
        if(checked || unsafe)return "unsafe";
        if(matches!=1 || !allow)return "choices";
        int[] q=candidate;
        if(q[0]<0 || q[1]<0 || q[2]>width || q[3]>height ||
                q[2]-q[0]<width/9 || q[3]-q[1]<Math.max(48,height/35) ||
                q[3]-q[1]>height/4)return "bounds";
        for(int[] p:alternatives){
            if(q[0]<p[2] && p[0]<q[2] && q[1]<p[3] && p[1]<q[3])return "overlap";
        }
        return "plain";
    }
    int[] plain(int width,int height){
        return "plain".equals(reason(width,height))?candidate.clone():null;
    }
}
