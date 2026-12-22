"""Privacy-minimized Android call state: no callers, numbers, or audio content."""
import re

QUERY = ("dumpsys telephony.registry | grep -E '^[[:space:]]*mCallState='; "
         "dumpsys audio | sed -n '/^Audio mode:/,+7p' | "
         "grep -oE 'MODE_(NORMAL|RINGTONE|IN_CALL|IN_COMMUNICATION|CALL_SCREENING|CALL_REDIRECT|COMMUNICATION_REDIRECT)'; true")
ACTIVE_MODES={"MODE_RINGTONE","MODE_IN_CALL","MODE_IN_COMMUNICATION","MODE_CALL_SCREENING","MODE_CALL_REDIRECT","MODE_COMMUNICATION_REDIRECT"}

def parse(raw):
    data=raw.decode("utf-8","replace")
    states=re.findall(r"^\s*mCallState=([0-9]+)\s*$",data,re.M)
    modes=set(re.findall(r"^\s*(MODE_[A-Z_]+)\s*$",data,re.M))
    if any(int(x)>0 for x in states) or modes&ACTIVE_MODES:return "active"
    if states or "MODE_NORMAL" in modes:return "idle"
    return "unknown"

# Used only immediately before a credential digit; never accepts a number or exposes audio.
BLOCK_SHELL=("call_state=$("+QUERY+"); "
             "printf '%s\n' \"$call_state\" | grep -Eq 'mCallState=[1-9]|MODE_(RINGTONE|IN_CALL|IN_COMMUNICATION|CALL_SCREENING|CALL_REDIRECT|COMMUNICATION_REDIRECT)' && exit 1; "
             "printf '%s\n' \"$call_state\" | grep -Eq 'mCallState=0|MODE_NORMAL' || exit 1; ")
