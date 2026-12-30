package org.phoneflow.cast;

public final class ViewerAccessTest {
    public static void main(String[] args){
        if(!ViewerAccessTest.class.desiredAssertionStatus())throw new AssertionError("use -ea");
        switch(args[0]){
            case "Product":
                ViewerAccess ready=new ViewerAccess(29,true,false,true);
                assert ready.granted() && ready.next(true,3).isEmpty();
                assert ready.next(true,0).contains("勾选") && !ready.next(true,0).contains("授权");
                assert ready.next(false,3).contains("关掉再打开");
                ViewerAccess missingPhone=new ViewerAccess(29,false,false,true);
                assert missingPhone.next(true,3).contains("电话");
                assert !missingPhone.next(true,3).contains("蓝牙");
                assert missingPhone.next(true,3).contains("打开应用信息");
                break;
            case "Compatibility":
                for(int api:new int[]{29,30,31,32,33,35}){
                    ViewerAccess bluetooth=new ViewerAccess(api,true,false,true);
                    assert bluetooth.granted()==(api<31);
                    assert bluetooth.next(true,2).contains("附近设备")== (api>=31);
                    ViewerAccess silent=new ViewerAccess(api,true,true,false);
                    assert !silent.granted() && silent.next(true,1).contains("打开通知设置");
                    assert !silent.next(true,1).contains("电话");
                }
                break;
            case "Counterexamples":
                for(int api:new int[]{29,31,33,35})for(int i=0;i<16;i++)for(int mask=0;mask<=7;mask++){
                    boolean calls=(i&1)!=0,nearby=(i&2)!=0,alerts=(i&4)!=0,reader=(i&8)!=0;
                    ViewerAccess access=new ViewerAccess(api,calls,nearby,alerts);
                    boolean permitted=calls && (api<31 || nearby) && alerts;
                    assert access.granted()==permitted;
                    assert access.next(reader,mask).isEmpty()==(permitted && reader && mask!=0);
                    assert access.missing().contains("附近设备")==(!nearby && api>=31);
                    assert access.missing().contains("电话")==!calls;
                    assert access.missing().contains("通知")==!alerts;
                }
                break;
            default:throw new AssertionError("unknown group");
        }
        System.out.println(args[0]+" ViewerAccess OK");
    }
}
