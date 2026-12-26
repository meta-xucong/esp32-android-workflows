#pragma once
#include <stdint.h>

// Aggregate, anonymous diagnostic evidence. No peer address, key, PIN, report,
// text or authorization. Calls use the firmware's dedicated diagnostic mutex.
struct BenchBleDiag {
  enum ConnectReason : uint8_t { NoConnect=0, Accepted=1, WindowClosed=2, Busy=3 };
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


// Last non-neutral fixed report stage, separate from automatic neutral release.
// A successful SDK enqueue does not prove the handset got the event.
struct BenchHidDiag {
  enum Stage : uint8_t { None=0, MissingCharacteristic=1, InvalidFixed=2,
    PolicyBlocked=3, ConnectionMissing=4, SubscriptionMissing=5, InterfaceMissing=6,
    SdkAccepted=7, SdkRejected=8 };
  uint32_t actions=0,neutrals=0,sdkCalls=0,sdkAccepted=0;
  uint8_t stage=None;
  int32_t sdkResult=0;
  bool interfaceKnown=false,notifyEnabled=false;
  void record(bool action,Stage outcome,bool iface,bool notify,int32_t result=0){
    if(!action){BenchBleDiag::increment(neutrals);return;}
    BenchBleDiag::increment(actions);stage=outcome;interfaceKnown=iface;notifyEnabled=notify;
    sdkResult=result;
    if(outcome==SdkAccepted||outcome==SdkRejected)BenchBleDiag::increment(sdkCalls);
    if(outcome==SdkAccepted)BenchBleDiag::increment(sdkAccepted);
  }
};

// Anonymous current-connection CCCD observations; never writes the CCCD.
// A bonded connection with no actual notification-enable callback is not ready.
struct BenchSubscription {
  uint32_t writes=0,enables=0,disables=0,invalid=0,linkGeneration=0;
  bool callbackEnabled=false;
  void resetLink(){BenchBleDiag::increment(linkGeneration);callbackEnabled=false;}
  void written(const uint8_t* data,uint16_t len,uint16_t offset,bool prepared){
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
