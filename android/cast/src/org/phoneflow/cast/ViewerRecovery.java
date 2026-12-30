package org.phoneflow.cast;

/** One listener at a time, with a bounded repair window per network change.
 * The service runs transitions on the main looper. An Android projection
 * ending is terminal, regardless of pending retries or network callbacks. */
final class ViewerRecovery {
    private static final int[] DELAYS={500,1000,2000,4000,8000,15000,30000};
    private boolean running,stopped;
    private int attempt;
    private volatile int bindings;
    private Object network;
    private volatile boolean blocked;
    private volatile int blocks;
    // Only the main looper updates the default network. Old callbacks must not
    // lift a restriction on a different network, or restart a stopped share.
    void available(Object id){
        if(stopped || id==null || id.equals(network))return;
        network=id;
        blocked=false;
        attempt=0;
    }
    void lost(Object id){
        if(!stopped && id!=null && id.equals(network))network=null;
    }
    boolean restriction(Object id,boolean on){
        if(stopped || id==null || !id.equals(network) || blocked==on)return false;
        if(on)blocks++;
        else attempt=0;
        blocked=on;
        return true;
    }
    boolean blocked(){return blocked;}
    int blocks(){return blocks;}
    boolean begin(){
        if(stopped || running || blocked)return false;
        running=true;
        return true;
    }
    void bound(){
        if(running && !stopped)bindings++;
    }
    int bindings(){return bindings;}
    int failed(boolean stable){
        if(!running || stopped)return -1;
        running=false;
        if(blocked)return -1;
        if(stable)attempt=0;
        return attempt<DELAYS.length?DELAYS[attempt++]:-1;
    }
    boolean changed(){
        if(stopped || running || blocked)return false;
        attempt=0;
        return true;
    }
    void stop(){stopped=true;running=false;}

    static String previous(String record){
        if("active".equals(record))return "interrupted";
        return record;
    }
    static String crashCode(Throwable error){
        return error instanceof OutOfMemoryError?"oom":"crash";
    }
    static String powerHint(boolean restricted,boolean saving){
        if(restricted)return "系统已限制本应用的后台活动，请在本应用的电池设置中检查。";
        if(saving)return "手机正处于省电模式，可能影响后台投屏。";
        return "";
    }
    static String explain(String code){
        switch(code){
            case "crash":return "上次投屏时应用发生异常退出。请重新开始投屏。";
            case "oom":return "上次投屏时应用内存分配失败。请暂时关闭不需要的应用，然后重新投屏。";
            case "pressure":return "上次进程中断前收到内存紧张提示。请暂时关闭不需要的应用，然后重新投屏。";
            case "interrupted":return "上次投屏进程中断，未收到停止回调。请检查后台耗电限制，避免清理该应用。";
            case "projection":return "系统已结束上次屏幕共享。请重新开始投屏。";
            case "reader":return "上次投屏时只读观察断开。请确认无障碍服务仍在运行。";
            case "permission":return "检测来电、蓝牙或通知权限失效，已停止共享。";
            case "startup":return "上次未能启动投屏，请检查授权并选择整个屏幕。";
            case "identity":return "本机投屏身份暂时不可用。请解锁后重试，保留原配对。";
            case "system":return "上次投屏服务已被系统关闭。请重新开始投屏。";
            default:return "";
        }
    }
}
