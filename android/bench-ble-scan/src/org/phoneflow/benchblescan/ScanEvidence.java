package org.phoneflow.benchblescan;

final class ScanEvidence {
    private final String target;
    int packets, names, hid, legacy, connectable;
    ScanEvidence(String target) {
        if (!target.matches("[0-9A-F]{2}(:[0-9A-F]{2}){5}")) throw new IllegalArgumentException("target");
        this.target = target;
    }
    boolean eligible(String address) { return target.equals(address); }
    boolean add(String address, String name, boolean hasHid, boolean isLegacy, boolean isConnectable) {
        if (!eligible(address)) return false;
        packets++; if ("PhoneFlow Bench Pointer".equals(name)) names++;
        if (hasHid) hid++; if (isLegacy) legacy++; if (isConnectable) connectable++;
        return true;
    }
}
