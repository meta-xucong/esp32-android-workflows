#pragma once
#include <stdint.h>

// Board-scoped attempt. A press already held at begin cannot satisfy it.
// Observation mode never permits a HID action, even during its 5s arm.
class BenchAttempt {
 public:
  enum Mode {None, Observe, Execute};
  enum State {Idle, Waiting, Complete, Expired};
  bool begin(uint32_t now,uint32_t token,Mode mode,bool released){
    tick(now);
    if(!released||!token||mode==None||state_==Waiting||token==token_)return false;
    token_=token;mode_=mode;state_=Waiting;until_=now+180000;pressed_=false;return true;
  }
  void tick(uint32_t now){if(state_==Waiting&&(int32_t)(now-until_)>=0){state_=Expired;pressed_=false;}}
  void press(uint32_t now){tick(now);if(state_==Waiting)pressed_=true;}
  bool release(uint32_t now){tick(now);if(state_!=Waiting||!pressed_)return false;state_=Complete;pressed_=false;return true;}
  void invalidate(){if(state_==Waiting){state_=Expired;pressed_=false;}}
  bool canExecute()const{return mode_==Execute&&state_==Complete;}
  uint32_t token()const{return token_;}
  Mode mode()const{return mode_;}
  State state()const{return state_;}
 private:
  uint32_t token_=0,until_=0;
  Mode mode_=None;State state_=Idle;bool pressed_=false;
};
