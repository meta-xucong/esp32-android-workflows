#include <cassert>
#include "../firmware/PhoneFlowButton/BenchGate.h"
#include "../firmware/PhoneFlowButton/BenchWire.h"
#include "../firmware/PhoneFlowButton/BenchButton.h"
#include "../firmware/PhoneFlowButton/BenchAttempt.h"
#include "../firmware/PhoneFlowButton/BenchPointer.h"
#include "../firmware/PhoneFlowButton/BenchBleDiag.h"
#include "../firmware/PhoneFlowButton/BenchAdvDiag.h"
static BenchRequest parse(const char* text){char line[160];strcpy(line,text);return benchParse(line,"123456789abc",0x1234,0x5678);}
int main(){
 BenchSubscription sub;
 uint8_t enable[2]={1,0},disable[2]={0,0},indicate[2]={2,0};
 sub.resetLink();
 assert(!sub.ready(true,true,true)); // bonded/cache only is not a new peer write
 sub.written(enable,2,0,false);
 assert(sub.ready(true,true,true)&&sub.writes==1&&sub.enables==1);
 assert(!sub.ready(false,true,true)&&!sub.ready(true,false,true)&&!sub.ready(true,true,false));
 sub.written(disable,2,0,false);assert(!sub.ready(true,true,true)&&sub.disables==1);
 sub.written(enable,2,0,false);assert(sub.ready(true,true,true));
 sub.resetLink();assert(!sub.ready(true,true,true)&&sub.linkGeneration==2);
 for(int n=1;n<=3;++n){sub.written(indicate,n,0,false);assert(!sub.ready(true,true,true));}
 sub.written(enable,2,1,false);sub.written(enable,2,0,true);assert(!sub.ready(true,true,true)&&sub.invalid==5);
 sub.written(enable,2,0,false);assert(sub.ready(true,true,true));

 assert(parse("v2 adv 00000007").kind==BenchRequest::AdvDiag);
 assert(parse("v2 adv 00000000").kind==BenchRequest::Invalid);
 BenchAdvDiag adv;assert(!adv.canStart());adv.advRc=adv.rspRc=0;adv.advStatus=0;assert(!adv.canStart());adv.rspStatus=0;assert(adv.canStart());
 adv.beginStart();adv.startReturned(0);assert(adv.startPending&&!adv.canStart()&&!adv.canStop());adv.started(0);assert(adv.active&&!adv.canStart()&&adv.canStop());
 adv.beginStop();adv.stopReturned(0);assert(!adv.canStop()&&!adv.canStart());adv.stopped(0);assert(adv.canStart());
 adv.beginStart();adv.startReturned(-1);assert(!adv.startPending&&!adv.active&&adv.canStart());
 adv.beginStart();adv.started(2);adv.startReturned(0);assert(!adv.active&&adv.canStart());
 adv.beginStart();adv.startReturned(0);adv.started(0);adv.beginStop();adv.stopReturned(-1);assert(!adv.canStop()&&!adv.canStart());
 BenchAdvDiag gated;gated.advRc=gated.advStatus=gated.rspRc=0;gated.rspStatus=1;assert(!gated.canStart());
 assert(pointerFixedReport(POINTER_MOVE)&&pointerFixedReport(POINTER_NEUTRAL));
 uint8_t click[3]={1,0,0};assert(!pointerFixedReport(click));
 uint8_t arbitrary[3]={0,17,0};assert(!pointerFixedReport(arbitrary));
 uint8_t vertical[3]={0,0,1};assert(!pointerFixedReport(vertical));
 // Inspect all Input items; buttons and padding plus 2 relative axes only.
 unsigned total=0,relative=0,size=0,count=0;bool mouse=false;
 for(size_t i=0;i<sizeof POINTER_MAP;){
    uint8_t tag=POINTER_MAP[i++];unsigned n=tag&3;if(n==3)n=4;
    assert(i+n<=sizeof POINTER_MAP);unsigned value=0;
    for(unsigned j=0;j<n;++j)value|=(unsigned)POINTER_MAP[i++]<<(8*j);
    if(tag==0x75)size=value;else if(tag==0x95)count=value;
    else if(tag==0x09&&value==2&&!mouse)mouse=true;
    else if(tag==0x81){total+=size*count;if(value&4)relative+=size*count;}
 }
 assert(mouse&&total==24&&relative==16);
 assert(parse("v2 info").kind==BenchRequest::Invalid);
 auto q=parse("v2 info 00000001");assert(q.kind==BenchRequest::Info&&q.query==1);
 auto ble=parse("v2 ble 00000005");assert(ble.kind==BenchRequest::BleDiag&&ble.query==5);
 assert(parse("v2 ble 00000000").kind==BenchRequest::Invalid);
 assert(parse("v2 ble 00000005 extra").kind==BenchRequest::Invalid);
 assert(parse("v2 hid 00000006").kind==BenchRequest::HidDiag);
 assert(parse("v2 hid 00000000").kind==BenchRequest::Invalid);
 BenchHidDiag hidStats;
 hidStats.record(true,BenchHidDiag::SubscriptionMissing,true,false);
 hidStats.record(false,BenchHidDiag::SdkAccepted,true,true,0);
 assert(hidStats.actions==1&&hidStats.neutrals==1&&hidStats.sdkCalls==0&&hidStats.stage==BenchHidDiag::SubscriptionMissing);
 hidStats.record(true,BenchHidDiag::SdkAccepted,true,true,0);
 assert(hidStats.actions==2&&hidStats.sdkCalls==1&&hidStats.sdkAccepted==1&&hidStats.stage==BenchHidDiag::SdkAccepted);
 BenchBleDiag telemetry;telemetry.opened();telemetry.connected(BenchBleDiag::Accepted);
 telemetry.encryption(0);telemetry.authentication(BenchBleDiag::StackFailure,0,5);
 telemetry.disconnected(19);telemetry.connected(BenchBleDiag::WindowClosed);
 telemetry.securityRejected();telemetry.keyPrompt();telemetry.confirmationRejected();
 assert(telemetry.windows==1&&telemetry.connects==2&&telemetry.rejects==1&&telemetry.encRequests==1);
 assert(telemetry.authEvents==1&&telemetry.authFail==1&&telemetry.authError==5&&telemetry.authOk==0);
 assert(telemetry.disconnects==1&&telemetry.disconnectReason==19&&telemetry.securityRejects==1);
 assert(telemetry.keyPrompts==1&&telemetry.confirmRejects==1);
 telemetry.authEvents=UINT32_MAX;telemetry.authFail=UINT32_MAX;
 telemetry.authentication(BenchBleDiag::StackFailure,0,6);
 assert(telemetry.authEvents==UINT32_MAX&&telemetry.authFail==UINT32_MAX);
 auto d=parse("v2 diag 00000002");assert(d.kind==BenchRequest::Diag&&d.query==2);
 auto begin=parse("v2 begin 00000003 observe");assert(begin.kind==BenchRequest::BeginObserve&&begin.query==3);
 assert(parse("v2 begin 00000004 execute").kind==BenchRequest::BeginExecute);
 assert(parse("v2 begin 00000000 execute").kind==BenchRequest::Invalid);
 BenchAttempt attempt;
 assert(!attempt.begin(100,1,BenchAttempt::Observe,false)); // held at begin
 assert(attempt.begin(120,2,BenchAttempt::Observe,true));
 assert(!attempt.release(140)); // release without fresh press
 attempt.press(160);assert(attempt.release(200));
 assert(!attempt.canExecute()); // observation arm cannot execute
 assert(attempt.begin(6000,3,BenchAttempt::Execute,true));
 attempt.press(6100);assert(attempt.release(6200));assert(attempt.canExecute());
 assert(!attempt.begin(6300,3,BenchAttempt::Execute,true)); // duplicate token
 assert(attempt.begin(6400,4,BenchAttempt::Execute,true));
 attempt.press(6500);attempt.invalidate();assert(!attempt.release(6600));
 assert(attempt.begin(7000,5,BenchAttempt::Execute,true));attempt.press(7001);
 assert(!attempt.release(187000));assert(!attempt.canExecute()); // late physical release
 assert(parse("v2 diag 00000000").kind==BenchRequest::Invalid);
 BenchButton button;assert(button.sample(40,false)==BenchButton::Ready);
 assert(button.sample(100,true)==BenchButton::None);
 assert(button.sample(120,false)==BenchButton::None); // short pulse not authorization
 assert(button.sample(160,false)==BenchButton::None);
 assert(button.rawPress==1&&button.rawRelease==1&&button.stablePress==0&&button.stableRelease==0);
 assert(button.sample(200,true)==BenchButton::None);
 assert(button.sample(240,true)==BenchButton::Press);
 assert(button.sample(260,false)==BenchButton::None);
 assert(button.sample(300,false)==BenchButton::Release);
 assert(button.stablePress==1&&button.stableRelease==1);
 BenchButton held;assert(held.sample(100,true)==BenchButton::None);
 assert(held.sample(140,true)==BenchButton::None); // cold boot held, no arm
 assert(held.sample(180,false)==BenchButton::None);
 assert(held.sample(220,false)==BenchButton::Ready);
 assert(held.stableRelease==0);
 BenchButton wrap;assert(wrap.sample(0xffffff00,false)==BenchButton::Ready);
 assert(wrap.sample(0xfffffff0,true)==BenchButton::None);
 assert(wrap.sample(24,true)==BenchButton::Press);
 assert(parse("v2 info 00000000").kind==BenchRequest::Invalid);
 assert(parse("v2 info 00000001 extra").kind==BenchRequest::Invalid);
 auto p=parse("v2 prepare 123456789abc 00001234 00005678 1 00000001 600");
 assert(p.kind==BenchRequest::Prepare&&p.command==1&&p.window==600);
 assert(parse("v2 execute 123456789abc 00001234 00005678 1 00000001").kind==BenchRequest::Execute);
 assert(parse("v2 prepare 123456789abc 00001234 00005678 1 00000001 1501").kind==BenchRequest::Invalid);
 assert(parse("v2 execute 123456789abc 00000001 00005678 1 00000001").kind==BenchRequest::Invalid);
 assert(parse("v2 execute 123456789abc 00001234 00005678 1 00000001 extra").kind==BenchRequest::Invalid);
 assert(parse("v2 execute 123456789abc 00001234 00005678 1 00000001 ").kind==BenchRequest::Invalid);
 assert(parse("v2 key 123456789abc 00001234 00005678 1 00000001").kind==BenchRequest::Invalid);
 assert(parse("v2  execute 123456789abc 00001234 00005678 1 00000001").kind==BenchRequest::Invalid);
 BenchGate g; assert(!g.execute(0,1,1));
 g.arm(100,10); assert(g.prepare(200,10,4,500));assert(!g.execute(700,10,4));assert(g.state()==BenchGate::Rejected);
 g.arm(100,11);assert(g.prepare(110,11,5,300));g.cancel();assert(!g.execute(120,11,5));
 g.arm(100,12);assert(g.prepare(110,12,6,300));assert(!g.execute(120,11,6));assert(g.execute(120,12,6));assert(!g.execute(121,12,6));g.finish();assert(g.state()==BenchGate::Unknown);g.cancel();assert(g.state()==BenchGate::Unknown);
 g.arm(0xfffffff0,13);assert(g.prepare(0xfffffff5,13,7,20));assert(g.execute(2,13,7));g.cancel();assert(g.state()==BenchGate::Unknown);
 g.arm(100,14);assert(!g.prepare(5000,14,8,1500));g.tick(5100);assert(g.state()==BenchGate::Rejected);
}
