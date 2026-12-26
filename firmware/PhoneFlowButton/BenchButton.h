#pragma once
#include <stdint.h>

// Polled debounce is the only authorization source. Interrupt edges are
// observation only and cannot arm or change this state machine.
class BenchButton {
 public:
  enum Event {None, Ready, Press, Release};
  Event sample(uint32_t now, bool down) {
    if(down!=rawDown){rawDown=down;rawChanged=now;rawDown?++rawPress:++rawRelease;}
    if(now-rawChanged<40)return None;
    if(!ready){if(!down){ready=true;stableDown=false;return Ready;}return None;}
    if(stableDown==down)return None;
    stableDown=down;stableChanged=now;
    if(down){++stablePress;return Press;}
    ++stableRelease;return Release;
  }
  bool ready=false,rawDown=false,stableDown=false;
  uint32_t rawChanged=0,stableChanged=0,rawPress=0,rawRelease=0,stablePress=0,stableRelease=0;
};
