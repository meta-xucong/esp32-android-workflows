#pragma once
#include "Navigation.h"
#include "Gestures.h"
#include <stdio.h>

// State shared only within one peer. The USB loop owns it, workers receive a
// bounded copy of an accepted job. Never retain text in the receipt.
namespace Fleet {
static constexpr int capacity=2;
// Only a synchronous refusal before enqueue can be retried. Never repeat an
// accepted report or an entire action. Release has its own small time budget.
enum class Submit { queued, full, failed };
struct Flow {
  unsigned paused=0,rejected=0,reports=0;
  bool timeout=false;
  template<class Valid,class Write,class Sleep>
  bool send(bool release,Valid valid,Write write,Sleep sleep){
    const unsigned start=paused;
    while(valid()){
      Submit result=write();
      if(result==Submit::queued){++reports;return true;}
      if(result==Submit::failed)return false;
      ++rejected;
      if(paused-start>=(release?160u:360u)||(!release&&paused>=720)){
        timeout=true;return false;
      }
      sleep(3);
      paused+=3;
    }
    return false;
  }
};
// A previously enrolled central often reconnects before the other phone's
// scanner sees a single advertisement. It can only take its own lane.
inline int arrival(uint8_t known,uint8_t pairing){
  if(known&pairing)return -1;
  uint8_t match=known?known:pairing;
  for(int i=0;i<capacity;++i)if(match==(1u<<i))return i;
  return -1;
}
inline bool validTag(const char* value){
  return strlen(value)==24 && strspn(value,"0123456789abcdef")==24;
}
struct Job {
  char op[12]={};
  Hid::Command hid;
  const Nav::Report* named=nullptr;
  uint32_t window=0,seq=0,generation=0;
  uint16_t conn=0xffff,iface=0xffff;
};
struct Session {
  Nav::Lease lease;
  Nav::Receipt receipt;
  Nav::ResumeGate resume,restore;
  uint32_t source=0,restored=0,writes[3]={},keepStart=0,keepMs=0;
  uint32_t aim=0,at=0;
  int x=0,y=0,edge=0,step=0;
  bool afterTap=false;
  bool kept(uint32_t now)const{return keepMs && now-keepStart<keepMs;}
  void reset(){
    lease.stop();resume.stop();restore.stop();
    restored=aim=source=0;afterTap=false;
  }
  void open(uint32_t now,uint32_t window){
    reset();lease.begin(now,window);
  }
  void expire(uint32_t now){
    // Keep only the radio alive. No operation ticket or click survives idle.
    if(!lease.active(now) && kept(now) && lease.window && lease.count!=UINT32_MAX){
      lease.last=now;lease.token=lease.aimToken=0;aim=0;afterTap=false;
    }
  }
  bool accept(const char* s,uint32_t boot,uint32_t now,bool ready,bool consumer,Job& job){
    unsigned long b,w,t,n;
    char payload[47]={},extra,canonical[112];
    if(sscanf(s,"nav do %lu %lu %lu %lu %11s%c",&b,&w,&t,&n,job.op,&extra)==5){
      snprintf(canonical,sizeof canonical,"nav do %lu %lu %lu %lu %s",b,w,t,n,job.op);
      job.named=Nav::lookup(job.op);
      if(!job.named)return false;
    }else if(sscanf(s,"nav act %lu %lu %lu %lu %11s %46s%c",&b,&w,&t,&n,job.op,payload,&extra)==6){
      int len=snprintf(canonical,sizeof canonical,"nav act %lu %lu %lu %lu %s %s",b,w,t,n,job.op,payload);
      if(len<0||len>=int(sizeof canonical)||!Hid::parse(job.op,payload,job.hid)||
         (job.hid.usage&&!consumer))return false;
    }else return false;
    if(strcmp(canonical,s)||b!=boot||!w||w!=lease.window||n!=lease.count+1)return false;
    const auto& g=job.hid;
    bool fine=!job.named && Hid::split(g.step);
    bool point=fine&&!strcmp(job.op,"point");
    if(fine&&!point && (!aim||n!=aim+1||now-at>7000||g.x!=x||g.y!=y||g.edge!=edge||step!=g.step))return false;
    if(!lease.consume(now,w,t,n,ready,point&&Hid::guided(g.step)))return false;
    job.seq=n;job.window=w;aim=0;
    return true;
  }
  void finish(const Job& job,uint32_t boot,uint32_t now,bool ok){
    ok=ok && job.window==lease.window && job.seq==lease.count;
    receipt.record(boot,job.window,job.seq,job.op,ok);
    const auto& g=job.hid;
    afterTap=ok && Hid::guided(g.step)&&!strcmp(job.op,"tap");
    if(ok&&Hid::split(g.step)&&!strcmp(job.op,"point")){
      aim=job.seq;at=now;x=g.x;y=g.y;step=g.step;edge=g.edge;
    }
  }
};
}
