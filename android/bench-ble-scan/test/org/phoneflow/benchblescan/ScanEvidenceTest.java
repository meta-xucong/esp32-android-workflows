package org.phoneflow.benchblescan;
public final class ScanEvidenceTest {
    public static void main(String[] args) {
        ScanEvidence e=new ScanEvidence("01:02:03:04:05:06");
        if(e.add("01:02:03:04:05:07","PhoneFlow Bench Pointer",true,true,true))throw new AssertionError("wrong physical address");
        if(e.packets!=0 || e.names!=0 || e.hid!=0)throw new AssertionError("unrelated counted");
        if(!e.add("01:02:03:04:05:06",null,true,true,true))throw new AssertionError("service only");
        if(!e.add("01:02:03:04:05:06","PhoneFlow Bench Pointer",false,true,true))throw new AssertionError("name only");
        if(e.packets!=2 || e.names!=1 || e.hid!=1 || e.legacy!=2 || e.connectable!=2)throw new AssertionError("counter");
        boolean rejected=false;try{new ScanEvidence("none");}catch(IllegalArgumentException expected){rejected=true;}
        if(!rejected)throw new AssertionError("invalid address");
        System.out.println("ScanEvidence passed: wrong-address rejection, separate name/service, count and invalid identity");
    }
}
