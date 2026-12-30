"""Transient conversation context only. Never used to locate, authorize or send."""
from collections import OrderedDict
from threading import Lock
import time


class ThreadContext:
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.windows=OrderedDict()
        self.lock=Lock()

    def forget(self,plan):
        with self.lock:
            for key in list(self.windows):
                if key[0]==plan:del self.windows[key]

    def observe(self,run,item,rows):
        visible=tuple(tuple(row) for row in rows)
        if not visible or not item.epoch:return visible
        key=(run["plan"],run["epoch"],*item.scope,item.epoch)
        with self.lock:
            now=self.clock()
            for old,(stamp,_) in list(self.windows.items()):
                if stamp+900<=now or old[0]==key[0] and old[1]!=key[1]:del self.windows[old]
            _,prior=self.windows.pop(key,(0,()))
            merged=extend(prior,visible)
            self.windows[key]=(now,merged[-20:])
            while len(self.windows)>64:self.windows.popitem(last=False)
            return merged


def extend(prior,visible):
    # An ambiguous or one-sided match must never supply old context.
    for n in range(min(len(prior),len(visible)),1,-1):
        anchor=visible[:n]
        if prior[-n:]!=anchor:continue
        if ({r[0] for r in anchor}!={"customer","operator"} or any(r[-1] for r in anchor)
            or not any(r[1]=="text" and len(r[2].strip())>=4 for r in anchor)
            or any(seq[i:i+n]==anchor for seq,start,stop in (
                (prior,0,len(prior)-n),(visible,1,len(visible)-n+1)) for i in range(start,stop))):
            break
        return prior[:-n][-max(0,20-len(visible)):] + visible if len(visible)<20 else visible
    return visible
