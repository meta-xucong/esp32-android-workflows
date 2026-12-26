"""Check actual Xtensa pointer-bench ELF wiring, not just source helper presence.

This is a fail-closed offline build gate for the selected Arduino-ESP32 toolchain.
No connected-device or flashing operation. If compiler ABI/layout changes,
inspect the new disassembly and update this gate instead of skipping evidence.
"""
import argparse
from pathlib import Path
import re
import subprocess

class LinkAuditError(ValueError):pass

def ensure(condition,reason):
    if not condition:raise LinkAuditError(reason)

def run(*args):
    return subprocess.run([str(x) for x in args],check=True,capture_output=True,text=True,encoding='utf-8',errors='strict',timeout=45).stdout

def call_index(lines,symbol):
    matches=[i for i,line in enumerate(lines) if re.search(r'\bcall\w*\s',line) and '<'+symbol in line]
    ensure(len(matches)==1,'expected exactly one linked call to '+symbol)
    return matches[0]

def literal_before(lines,index,register):
    found=[]
    for line in lines[max(0,index-22):index]:
        m=re.search(r'\bl32r\s+'+register+r',\s*([0-9a-f]+)\b',line)
        if m:found.append(int(m.group(1),16))
    ensure(bool(found),'missing linked literal for '+register)
    return found[-1]

def literal32(text,address):
    m=re.search(r'^\s*'+f'{address:x}'+r'\s+([0-9a-f]{8})\s',text,re.M)
    ensure(m is not None,'missing ELF literal bytes')
    return int.from_bytes(bytes.fromhex(m.group(1)),'little')

def symbol_address(output,name):
    hits=re.findall(r'^([0-9a-f]+)\s+\w\s+'+re.escape(name)+r'$',output,re.M)
    ensure(len(hits)==1,'missing or ambiguous ELF symbol '+name)
    return int(hits[0],16)

def audit(elf,objdump,nm):
    elf=Path(elf)
    ensure(elf.is_file(),'ELF missing')
    symbols=run(nm,'-C',elf)
    def dis(name):
        text=run(objdump,'-d','--disassemble='+name,'-C',elf)
        ensure('<'+name+'>:' in text,'missing linked body '+name)
        return text.splitlines()
    def read32(address):return literal32(run(objdump,'-s',f'--start-address=0x{address:x}',f'--stop-address=0x{address+4:x}',elf),address)
    callback='advGap(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*)'
    callback_address=symbol_address(symbols,callback)
    sdk_set='BLEDevice::setCustomGapHandler(void (*)(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*))'
    sdk_dispatch='BLEDevice::gapEventHandler(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*)'
    setup=dis('setup()')
    reg=call_index(setup,sdk_set);adv=call_index(setup,'esp_ble_gap_config_adv_data_raw');rsp=call_index(setup,'esp_ble_gap_config_scan_rsp_data_raw')
    ensure(reg<adv<rsp,'configuration call ordering changed')
    ensure(not any('BLEAdvertising::addServiceUUID' in line for line in setup),'pointer setup still references old advertising wrapper')
    ensure(read32(literal_before(setup,reg,'a10'))==callback_address,'registered function pointer is not actual advGap')
    for i,n in ((adv,11),(rsp,25)):
        ensure(any(re.search(r'\bmovi(?:\.n)?\s+a11,\s*'+str(n)+r'\b',line) for line in setup[max(0,i-6):i]),'linked raw payload size mismatch')
    # SDK setter and dispatch use the same linked callback storage literal;
    # the actual forwarding instruction is an indirect call of that pointer.
    storage=symbol_address(symbols,'BLEDevice::m_customGapHandler')
    setter=dis(sdk_set);setter_literal=literal_before(setter,len(setter),'a8')
    ensure(read32(setter_literal)==storage and any(re.search(r'\bs32i(?:\.n)?\s+a2,\s*a8,\s*0\b',line) for line in setter),'callback setter not wired')
    dispatch=dis(sdk_dispatch);forward=[]
    for i,line in enumerate(dispatch):
        m=re.search(r'\bl32r\s+a4,\s*([0-9a-f]+)\b',line)
        if m and int(m.group(1),16)==setter_literal:
            block='\n'.join(dispatch[i:i+8])
            if re.search(r'\bl32i(?:\.n)?\s+a4,\s*a4,\s*0\b',block) and re.search(r'\bcallx8\s+a4\b',block):forward.append(i)
    ensure(len(forward)==1,'SDK GAP dispatch not calling registered callback storage')
    dis(callback) # retained event-processing body, plus source lifecycle tests
    loop=dis('loop()');call_index(loop,'esp_ble_gap_start_advertising')
    ensure(any('call' in line and '<stopPointerAdvertising()>' in line for line in loop),'linked expiry stop path missing')
    call_index(dis('stopPointerAdvertising()'),'esp_ble_gap_stop_advertising')
    return {'setup_raw_data_bytes':11,'setup_scan_response_bytes':25,'callback_pointer_matches':True,
            'sdk_dispatch_matches':True,'loop_start_linked':True,'loop_stop_linked':True,'hardware_verified':False}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--elf',type=Path,required=True);p.add_argument('--objdump',type=Path,required=True);p.add_argument('--nm',type=Path,required=True);a=p.parse_args()
    try:print(audit(a.elf,a.objdump,a.nm))
    except LinkAuditError as e:p.exit(2,'LINK AUDIT FAILED: '+str(e)+'\n')
