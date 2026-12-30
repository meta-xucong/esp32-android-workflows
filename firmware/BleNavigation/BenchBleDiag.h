#pragma once
#include <stdint.h>

// Aggregate, anonymous diagnostic evidence. No peer address, key, PIN, report,
// text or authorization. Calls use the firmware's dedicated diagnostic mutex.
struct BenchBleDiag {
  enum ConnectReason : uint8_t { NoConnect=0, Accepted=1, WindowClosed=2, Busy=3, NotBonded=4 };
  enum AuthOutcome : uint8_t { NoAuth=0, Verified=1, StackFailure=2, PeerMismatch=3, LinkInvalid=4, ModeRejected=5 };
  uint32_t windows=0,connects=0,rejects=0,encRequests=0,authEvents=0,authOk=0,authFail=0,
           disconnects=0,securityRejects=0,keyPrompts=0,confirmRejects=0;
  uint8_t connectReason=NoConnect,authMode=0,authError=0,authOutcome=NoAuth;
  uint16_t disconnectReason=0;
  int32_t encResult=0;

  static void increment(uint32_t& value){if(value!=UINT32_MAX)++value;}
  void opened(){increment(windows);}
  void connected(ConnectReason reason){
    increment(connects);connectReason=reason;
    if(reason!=Accepted)increment(rejects);
  }
  void encryption(int32_t result){increment(encRequests);encResult=result;}
  void authentication(AuthOutcome outcome,uint8_t mode,uint8_t error){
    increment(authEvents);authOutcome=outcome;authMode=mode;authError=error;
    if(outcome==Verified)increment(authOk);else increment(authFail);
  }
  void disconnected(uint16_t reason){increment(disconnects);disconnectReason=reason;}
  void securityRejected(){increment(securityRejects);}
  void keyPrompt(){increment(keyPrompts);}
  void confirmationRejected(){increment(confirmRejects);}
};


// Anonymous current-connection CCCD observations; never writes the CCCD.
// A bonded connection with no actual notification-enable callback is not ready.
struct BenchSubscription {
  uint32_t writes=0,enables=0,disables=0,invalid=0,linkGeneration=0;
  bool callbackEnabled=false, touched=false;
  void resetLink(){BenchBleDiag::increment(linkGeneration);callbackEnabled=touched=false;invalid=0;}
  void written(const uint8_t* data,uint16_t len,uint16_t offset,bool prepared){
    touched=true;
    BenchBleDiag::increment(writes);
    if(prepared||offset||len!=2||!data||data[1]!=0||data[0]>1){
      BenchBleDiag::increment(invalid);callbackEnabled=false;return;
    }
    callbackEnabled=data[0]==1;
    if(callbackEnabled)BenchBleDiag::increment(enables);
    else BenchBleDiag::increment(disables);
  }
  bool ready(bool permitted,bool iface,bool sdkEnabled) const {
    return permitted&&iface&&callbackEnabled&&sdkEnabled;
  }
};
