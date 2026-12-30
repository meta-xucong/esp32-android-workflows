#include <assert.h>
#include "../../firmware/BleNavigation/FleetCore.h"

int main(){
  // A busy central cannot hold up its neighbour. Each has one submission.
  Fleet::Flow left,right;
  auto ready=[](){return true;};
  auto success=[](){return Fleet::Submit::queued;};
  auto noDelay=[](unsigned){assert(false);};
  unsigned attempts=0;
  assert(left.send(false,ready,[&](){
    return ++attempts<4?Fleet::Submit::full:Fleet::Submit::queued;
  },[&](unsigned){
    if(!right.reports)assert(right.send(false,ready,success,noDelay));
  }));
  assert(left.reports==1&&right.reports==1&&attempts==4&&left.paused==9&&!right.paused);
  // The wait observes cancellation/generation changes before another write.
  bool current=true;
  auto full=[](){return Fleet::Submit::full;};
  assert(!left.send(false,[&](){return current;},full,[&](unsigned){current=false;}));
  assert(left.rejected==4&&left.reports==1&&!left.timeout);
  assert(!left.send(false,ready,[](){return Fleet::Submit::failed;},noDelay));
  auto tick=[](unsigned){};
  assert(!right.send(false,ready,full,tick)&&right.timeout&&right.paused==360);
  assert(!right.send(false,ready,full,tick)&&right.paused==720);
  assert(right.send(true,ready,success,noDelay)&&right.reports==2);
  assert(!right.send(true,ready,full,tick)&&right.paused<900);
  assert(Fleet::arrival(2,1)==1 && Fleet::arrival(1,2)==0);
  assert(Fleet::arrival(0,1)==0 && Fleet::arrival(0,2)==1);
  assert(Fleet::arrival(3,0)<0 && Fleet::arrival(1,1)<0 && Fleet::arrival(0,0)<0);
  Fleet::Session a,b;
  a.open(0,10);b.open(0,11);
  a.lease.issue(10,20,true);b.lease.issue(10,21,true);
  Fleet::Job wrong{},x{},y{},replay{};
  assert(!b.accept("nav do 1 10 20 1 tab",1,20,true,true,wrong));
  assert(a.accept("nav do 1 10 20 1 tab",1,20,true,true,x));
  assert(b.accept("nav do 1 11 21 1 scroll",1,20,true,true,y));
  assert(!a.accept("nav do 1 10 20 1 tab",1,21,true,true,replay));
  a.finish(x,1,60,false);a.reset();b.finish(y,1,70,true);
  assert(b.receipt.ok&&b.receipt.matches(1,11,1)&&!b.receipt.matches(1,10,1));
  assert(!a.receipt.ok&&!a.lease.window);
  // Prove the long-lived radio window can outlast the idle input permit,
  // including a wrap of millis(). No stale lease or point ticket survives.
  b.keepStart=0xffffff00;b.keepMs=86400000;
  b.lease.last=b.keepStart;b.lease.issue(b.keepStart+500,30,true);
  b.aim=1;
  for(uint32_t i=1;i<1440;i++){
    uint32_t now=b.keepStart+i*60000;
    b.expire(now);
    assert(b.lease.active(now));
    if(i>=10)assert(!b.lease.token&&!b.aim);
  }
  assert(!b.kept(b.keepStart+86400000));
  assert(Fleet::validTag("abcdef0123456789abcdef01"));
  assert(!Fleet::validTag("abcdef0123456789abcdef01x"));
  return 0;
}
