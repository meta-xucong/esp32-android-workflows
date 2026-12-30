#pragma once
#include <stdint.h>
#include <string.h>

// Version 1/2 named motions remain wire-compatible.
namespace Nav {
struct Report { const char *name; bool keyboard; uint8_t bytes[8]; };
// Volatile, one-deep receipt. No gesture arguments, text or tickets retained.
struct Receipt {
  uint32_t boot=0, window=0, seq=0;
  char op[12]={};
  bool ok=false;
  void record(uint32_t b,uint32_t w,uint32_t n,const char *name,bool sent){
    boot=b;window=w;seq=n;ok=sent;
    strncpy(op,name,sizeof(op)-1);op[sizeof(op)-1]=0;
  }
  bool matches(uint32_t b,uint32_t w,uint32_t n) const {
    return n && b==boot && w==window && n==seq;
  }
};
static constexpr Report motions[] = {
  {"move", false, {0, 16, 0, 0}},
  {"scroll", false, {0, 0, 0, 0xfc}},
  {"tab", true, {0, 0, 0x2b}},
  {"down", true, {0, 0, 0x51}},
  {"page", true, {0, 0, 0x4e}},
  {"f8", true, {0, 0, 0x41}},
};
inline const Report* lookup(const char *word) {
  for (auto &motion : motions) if (!strcmp(word,motion.name)) return &motion;
  return nullptr;
}
// USB can request a new radio window, never a motion or a new pairing.
// A physical stop overrides even a freshly issued start request.
struct ResumeGate {
  bool held=false;
  uint32_t issued=0, token=0;
  void stop(bool physical=false) { token=0; if (physical) held=true; }
  void issue(uint32_t now, uint32_t fresh, bool idle) {
    issued=now;
    token=idle && !held ? fresh : 0;
  }
  bool take(uint32_t now, uint32_t supplied) {
    const bool ok=!held && token && token==supplied && now-issued<10000;
    token=0;
    return ok;
  }
};
struct Lease {
  uint32_t window=0, issued=0, token=0, last=0, count=0, aimToken=0;
  static constexpr uint32_t lifetime=600000; // idle time, not total task time
  void begin(uint32_t now, uint32_t id) {
    window=id; last=now; token=aimToken=0; count=0;
  }
  void stop() { window=token=aimToken=0; }
  bool active(uint32_t now) const {
    return window && now-last<lifetime && count!=UINT32_MAX;
  }
  void issue(uint32_t now, uint32_t fresh, bool ready, bool afterTap=false) {
    token=active(now)&&ready&&(!count || now-last>=450) ? fresh : 0;
    // A completed guided tap can be followed by an unpressed approach.
    // It starts a fresh 450ms interval before the next possible press.
    aimToken=active(now)&&ready&&afterTap&&count&&!token ? fresh : 0;
    issued=now;
  }
  bool consume(uint32_t now,uint32_t id,uint32_t supplied,uint32_t seq,bool ready,bool approach=false) {
    bool permit=(token && supplied==token) || (approach && aimToken && supplied==aimToken);
    bool ok=ready && active(now) && id==window && permit
        && now-issued<2000 && seq==count+1;
    token=aimToken=0;
    if (ok) { ++count; last=now; }
    return ok;
  }
};
}
