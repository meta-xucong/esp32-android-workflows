package org.phoneflow.cast;

/** Projection prerequisites shared by the screen and foreground service. */
final class ViewerAccess {
    final boolean phone,nearby,notifications;
    ViewerAccess(int sdk,boolean phone,boolean bluetooth,boolean notifications){
        this.phone=phone;
        this.nearby=sdk<31 || bluetooth;
        this.notifications=notifications;
    }
    boolean granted(){return phone && nearby && notifications;}
    String missing(){
        String result="";
        if(!phone)result="电话（检测来电）";
        if(!nearby)result+=(result.isEmpty()?"":"、")+"附近设备（蓝牙）";
        if(!notifications)result+=(result.isEmpty()?"":"、")+"通知";
        return result;
    }
    String next(boolean reader,int mask){
        if(!reader)return "只读观察未连接。请点「开启 PhoneFlow 只读观察」。若开关已开，请关掉再打开。";
        if(!granted()){
            if(phone && nearby)return "通知已关闭。请点「打开通知设置」，允许本应用发送通知。";
            return "还缺"+missing()+"。请点「申请缺少的权限」。没有弹窗时，点「打开应用信息」检查权限。";
        }
        if(mask==0)return "请在下方勾选至少一个要投屏的应用。";
        return "";
    }
}
