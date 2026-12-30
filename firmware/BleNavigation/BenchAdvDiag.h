#pragma once
#include <stdint.h>
#include <limits.h>

// Legacy BLE payloads: HID service+appearance in advertisement, full normal
// lab device name in scan response. Never impersonate another peripheral.
struct BenchAdvDiag {
  static constexpr int32_t Unseen=INT32_MIN;
  int32_t advRc=Unseen,rspRc=Unseen,advStatus=Unseen,rspStatus=Unseen;
  int32_t startRc=Unseen,startStatus=Unseen,stopRc=Unseen,stopStatus=Unseen;
  uint32_t starts=0,stops=0;
  bool startPending=false,stopPending=false,active=false,stopAttempted=false;
  static void bump(uint32_t& v){if(v!=UINT32_MAX)++v;}
  bool configured()const{return advRc==0&&rspRc==0&&advStatus==0&&rspStatus==0;}
  bool canStart()const{return configured()&&!startPending&&!stopPending&&!active;}
  void beginStart(){bump(starts);startPending=true;stopAttempted=false;startRc=Unseen;startStatus=Unseen;}
  void startReturned(int32_t rc){startRc=rc;if(rc!=0)startPending=false;}
  void started(int32_t status){startStatus=status;startPending=false;active=status==0;}
  bool canStop()const{return active&&!stopPending&&!stopAttempted;}
  void beginStop(){bump(stops);stopPending=true;stopAttempted=true;stopRc=Unseen;stopStatus=Unseen;}
  void stopReturned(int32_t rc){stopRc=rc;if(rc!=0)stopPending=false;}
  void stopped(int32_t status){stopStatus=status;stopPending=false;if(status==0)active=false;}
  void connected(){active=false;}
};
