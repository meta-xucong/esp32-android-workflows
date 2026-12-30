#pragma once
#include "Radio.h"
#include "FleetRun.h"

// The envelope names the physical phone on *every* request. No ambient
// current-phone switch exists. Each reply echoes both route and request.
static FleetPort* laneFor(const char* tag,bool allocate){
  FleetPort* freeSlot=nullptr;
  for(auto& p:lanes){
    if(!strcmp(p.tag,tag))return &p;
    if(!p.connected()&&!p.busy&&!p.pending&&!p.closing&&!p.session.kept(millis())&&
       !p.session.lease.window && !p.failed && physical!=&p-lanes && standby!=&p-lanes &&
       (!freeSlot||!p.tag[0]))freeSlot=&p;
  }
  if(!allocate||!freeSlot)return nullptr;
  auto& p=*freeSlot;
  p.session=Fleet::Session();
  p.diag=BenchBleDiag();
  p.flow=Fleet::Flow();p.stalls=0;p.cause=0;p.lastError=0;p.elapsed=0;
  memcpy(p.tag,tag,25);
  return &p;
}
struct FleetView {
  bool valid=false,cacheable=false,cached=false,ready=false;
  bool enabled[3]={};
  uint32_t writes[3]={},revision=0,generation=0;
  BenchBleDiag diag;
  int consumer=0;
  explicit FleetView(FleetPort& p){
    portENTER_CRITICAL(&bleDiagMux);
    valid=p.usable()&&!panicStop&&!p.cancel;
    generation=p.generation;revision=p.changes;diag=p.diag;
    for(int i=0;i<3;i++){
      auto& c=p.sub[i];
      enabled[i]=valid&&c.callbackEnabled&&!c.invalid;
      writes[i]=c.writes;
    }
    cacheable=valid&&!p.fresh&&!p.sub[0].touched&&!p.sub[1].touched;
    cached=cacheable && p.session.restored==generation && generation;
    ready=cached||(enabled[0]&&enabled[1]);
    consumer=enabled[2]?1:cached&&!p.sub[2].touched?2:0;
    portEXIT_CRITICAL(&bleDiagMux);
  }
};
static void describe(FleetPort& p,unsigned long q){
  FleetView v(p);
  auto& s=p.session;auto& l=s.lease;
  auto now=millis();
  int bonds=esp_ble_get_bond_device_num();
  bool safe=bootReady&&watchdogReady&&button.ready&&digitalRead(0)==HIGH&&!panicStop;
  bool idle=safe&&!p.pending&&!p.connected()&&!p.busy&&!p.closing&&!l.window&&physical<0;
  bool live=v.valid&&l.active(now);
  if(!p.busy){
    s.source=v.generation;p.observed=v.revision;
    l.issue(now,nonce(),safe&&live&&v.ready,s.afterTap);
    s.resume.issue(now,nonce(),idle&&bonds>0&&bonds<=8);
    s.restore.issue(now,nonce(),safe&&live&&v.cacheable&&!v.cached);
  }
  Serial.printf(R"({"v":3,"ext":1,"corners":1,"rapid":1,"guided":1,"type":"nav","query":%lu,"board":"%s","boot":%lu,"window":%lu,"ttl":%lu,"link":%lu,"paired":%d,"adv":%d,"mouse":%d,"keys":%d,"mw":%lu,"kw":%lu,"count":%lu,"ticket":%lu,"aim":%lu,"resume":%lu,"held":%d,"bonds":%d,"conn":%u,"auth":%u,"mode":%u,"err":%u,"dc":%u,"restore":%lu,"cached":%d,"consumer":%d})",
    q,board,(unsigned long)boot,(unsigned long)l.window,
    (unsigned long)(l.active(now)?Nav::Lease::lifetime-(now-l.last):0),
    (unsigned long)v.generation,live,p.pending.load(),v.enabled[0],v.enabled[1],
    (unsigned long)v.writes[0],(unsigned long)v.writes[1],(unsigned long)l.count,
    (unsigned long)l.token,(unsigned long)l.aimToken,(unsigned long)s.resume.token,panicStop.load(),bonds,
    v.diag.connectReason,v.diag.authOutcome,v.diag.authMode,v.diag.authError,v.diag.disconnectReason,
    (unsigned long)s.restore.token,v.cached,v.consumer);
}
static void answer(const char* state){Serial.printf("{\"type\":\"%s\"}",state);}
static void command(FleetPort& p,const char* line){
  unsigned long b=0,w=0,t=0,n=0;
  char tag[25]={},extra,op[12]={};
  auto& s=p.session;
  if(sscanf(line,"nav status %lu%c",&n,&extra)==1&&n){describe(p,n);return;}
  if(!strcmp(line,"nav health")){
    if(p.busy){answer("working");return;}
    Serial.printf(R"({"type":"health","cause":%u,"ms":%lu,"reports":%u,"backoff":%u,"stalls":%lu,"rc":%ld})",
      p.cause,(unsigned long)p.elapsed,p.flow.reports,p.flow.paused,(unsigned long)p.stalls.load(),(long)p.lastError);
    return;
  }
  if(sscanf(line,"nav receipt %lu %lu %lu%c",&b,&w,&n,&extra)==3){
    auto& r=s.receipt;
    if(r.matches(b,w,n))Serial.printf(R"({"type":"result","boot":%lu,"window":%lu,"seq":%lu,"op":"%s","accepted":%d})",b,w,n,r.op,r.ok);
    else if(p.busy&&b==boot&&p.job.window==w&&p.job.seq==n)answer("working");
    else answer("unknown");
    return;
  }
  if(!strcmp(line,"nav stop")||!strcmp(line,"!")){
    if(physical==&p-lanes)physical=standby=-1;
    if(standby==&p-lanes)standby=-1;
    closePort(p,true);answer("closed");return;
  }
  if(panicStop||!button.ready||digitalRead(0)==LOW||!bootReady){answer("held");return;}
  if(sscanf(line,"nav pair %lu%c",&b,&extra)==1&&b==boot&&allIdle()&&(physical<0||physical==&p-lanes)){
    physical=&p-lanes;physicalUntil=millis()+90000;answer("await_button");return;
  }
  if(sscanf(line,"nav standby %lu%c",&b,&extra)==1&&b==boot&&allIdle()&&physical>=0&&physical!=&p-lanes){
    BondRoute::Peer existing;
    if(lookupBond(p.tag,existing)){standby=&p-lanes;answer("standby");return;}
    answer("bond_unavailable");return;
  }
  if(sscanf(line,"nav target %lu %lu %24s%c",&b,&t,tag,&extra)==3&&
     b==boot&&physical<0&&!strcmp(tag,p.tag)&&s.resume.take(millis(),t)){
    answer(beginPeer(p,false)?"opening":"bond_unavailable");return;
  }
  if(sscanf(line,"nav restore %lu %lu %lu%c",&b,&w,&t,&extra)==3&&b==boot&&w==s.lease.window&&
     s.restore.take(millis(),t)&&!p.busy){
    FleetView v(p);
    if(v.cacheable&&v.generation==s.source&&s.lease.active(millis())){
      s.restored=v.generation;answer("restored");return;
    }
  }
  if(sscanf(line,"nav keep %lu %lu %lu%c",&b,&w,&t,&extra)==3&&b==boot&&w&&w==s.lease.window&&
     t<=86400&&p.usable()&&s.lease.active(millis())){
    s.keepMs=t*1000;s.keepStart=millis();answer("kept");return;
  }
  if(sscanf(line,"nav %11s %lu %lu %lu %lu",op,&b,&w,&t,&n)==5&&
     (!strcmp(op,"do")||!strcmp(op,"act"))&&b==boot&&w&&w==s.lease.window&&n==s.lease.count+1&&!p.busy){
    FleetView v(p);
    p.job=Fleet::Job();
    if(s.accept(line,boot,millis(),v.ready&&v.generation==s.source&&v.revision==p.observed,
                v.consumer!=0,p.job)){
      p.job.generation=v.generation;p.job.conn=p.conn;p.job.iface=p.iface;
      p.busy=true;p.done=false;
      xTaskNotifyGive(p.worker);
      answer("working");return;
    }
    p.job=Fleet::Job();
    Serial.printf(R"({"type":"refused","boot":%lu,"window":%lu,"seq":%lu})",b,w,n);return;
  }
  answer("unknown");
}
static void processFleet(char* line){
  if(!strcmp(line,"!")){haltFleet();return;}
  // Discovery cannot select a channel, issue a ticket or move a phone.
  unsigned long q;char extra;
  if(sscanf(line,"nav status %lu%c",&q,&extra)==1&&q){
    Serial.printf(R"({"type":"fleet","v":4,"query":%lu,"board":"%s","slots":2,"bonds":%d,"held":%d,"active":%d})" "\n\n",
      q,board,esp_ble_get_bond_device_num(),panicStop.load(),int(lanes[0].usable())+int(lanes[1].usable()));
    return;
  }
  if(strncmp(line,"pf4 ",4)||strlen(line)<40||line[28]!=' '||line[37]!=' ')return;
  line[28]=line[37]=0;
  char* tag=line+4;char* id=line+29;
  if(!Fleet::validTag(tag)||strspn(id,"0123456789abcdef")!=8)return;
  const char* body=line+38;
  auto* p=laneFor(tag,!strncmp(body,"nav status ",11));
  Serial.printf("pf4 %s %s ",tag,id);
  if(p)command(*p,body);else answer("no_lane");
  Serial.print("\n\n");
  Serial.write('\n');
}
void loop(){
  physicalButton();maintainRadio();
  static char line[160];static size_t n=0;static bool discard=false;
  for(int i=0;i<196&&Serial.available();++i){
    char c=Serial.read();
    if(c=='\n'){
      if(!discard){line[n]=0;processFleet(line);}
      memset(line,0,sizeof line);n=0;discard=false;
    }else if(c<' '||c>'~'||n>=sizeof(line)-1)discard=true;
    else if(!discard)line[n++]=c;
  }
  delay(2);
}
