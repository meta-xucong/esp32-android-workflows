#pragma once
#include <stdint.h>

// Single fixed bench action. No persistent action queue; only one physical
// confirmation per session. Wrap-safe for bounded durations < 2^31.
class BenchGate {
 public:
  enum State { Idle, Armed, Prepared, Dispatched, Unknown, Rejected };
  void arm(uint32_t now, uint32_t session) {
    session_=session; command_=0; until_=now+5000; state_=Armed;
  }
  bool prepare(uint32_t now,uint32_t session,uint32_t command,uint32_t window) {
    if(state_!=Armed || session!=session_ || !command || !window || window>1500 || expired(now)) return false;
    const uint32_t proposed=now+window;
    if((int32_t)(proposed-until_)>0) return false;
    command_=command; until_=proposed; state_=Prepared; return true;
  }
  bool execute(uint32_t now,uint32_t session,uint32_t command) {
    if(state_!=Prepared || session!=session_ || command!=command_) return false;
    if(expired(now)){state_=Rejected;return false;}
    state_=Dispatched;return true;
  }
  void cancel() {state_=(state_==Dispatched||state_==Unknown)?Unknown:Rejected;}
  void finish() {if(state_==Dispatched)state_=Unknown;}
  void tick(uint32_t now){if((state_==Armed||state_==Prepared)&&expired(now))state_=Rejected;}
  State state() const {return state_;}
  uint32_t session() const {return session_;}
 private:
  bool expired(uint32_t now) const {return (int32_t)(now-until_)>=0;}
  State state_=Idle; uint32_t session_=0,command_=0,until_=0;
};
