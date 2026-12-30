#include "main.cpp"
#include "BondRoute.h"
using std::to_string;
// Count only the physical report cadence. No host or Android timing here.
struct MotionClock {
  int ms=0,x=0,y=0,presses=0,releases=0;
  bool write(Hid::Port port,const uint8_t *r,bool release){
    assert(port==Hid::Mouse);
    if(r[0])presses++;
    if(release)releases++;
    auto clamp=[](int v,int max){return v<0?0:(v>max?max:v);};
    x=clamp(x+int8_t(r[1]),594);
    y=clamp(y+int8_t(r[2]),1316);
    return true;
  }
  bool wait(int waitMs){ms+=waitMs;return true;}
};
static void speedTest(){
  for(int mode:{2,5,4,3,6,8,9,10,11}){
    int total=0;
    for(auto point:{std::make_pair(297,658),std::make_pair(416,1205),std::make_pair(89,132)}){
      MotionClock d;d.x=594;d.y=1316;
      int x=point.first,y=point.second;
      if(Hid::corners(mode)||Hid::rapid(mode)){
        if(2*x>594)x-=595;
        if(2*y>1316)y-=1317;
      }
      string payload=to_string(x)+","+to_string(y)+",0,0,0,"+to_string(mode)+",2632";
      for(auto op:{"point","tap"}){
        if(Hid::rapid(mode)&&!strcmp(op,"point"))continue;
        Hid::Command c;
        assert(Hid::parse(op,payload.c_str(),c) && Hid::perform(d,c));
        assert(d.x==point.first && d.y==point.second);
        if(!strcmp(op,"point"))assert(!d.presses && !d.releases);
      }
      assert(d.presses==1 && d.releases==1);
      if(Hid::rapid(mode))assert(d.ms<1000);
      total+=d.ms;
      printf("mode %d target %d %d synthetic_ms %d\n",mode,point.first,point.second,d.ms);
    }
    if(mode==2)assert(total>14000);
    else if(Hid::rapid(mode))assert(total<1950);
    else assert(total<(mode==5?3000:8400));
  }
}
string sendLine(const string &s){
  Serial.incoming=s+"\n";
  Serial.output.clear();
  while(Serial.available())loop();
  return Serial.output;
}
void ready(){
  linked=true;invalidated=false;pairing=false;advertise=false;
  uint8_t on[]={1,0};
  for(auto channel:{&mouseSubscription,&keyboardSubscription,&consumerSubscription}){
    channel->resetLink();
    channel->written(on,2,0,false);
  }
}
string next(const string& task){
  ticks+=500;
  auto s=sendLine("nav status 124");
  assert(s.find("\"v\":3")!=string::npos && lease.token);
  return "nav act "+to_string(boot)+" "+to_string(lease.window)+" "+to_string(lease.token)+" "+
         to_string(lease.count+1)+" "+task;
}
void press(){
  pressed=true;loop();ticks+=60;loop();pressed=false;loop();ticks+=60;loop();
}
int main(int argc,char** argv){
  if(argc==1)speedTest();
  struct Record {
    uint8_t bd_addr[6];
    struct {int key_mask; struct { uint8_t static_addr[6]; } pid_key;} bond_key;
  };
  Record entries[2]={};
  entries[0].bd_addr[0]=10;entries[1].bd_addr[0]=20;
  entries[1].bond_key.pid_key.static_addr[0]=30;
  BondRoute::Peer choice;
  auto pick=[&](int first,int n=2){
    return BondRoute::find(entries,n,2,first!=0,[&](const uint8_t* v){return v[0]==first;},choice);
  };
  assert(pick(0,1)==0 && pick(0)<0 && pick(30)<0);
  assert(pick(10,1)==0 && pick(20,1)<0);
  entries[1].bond_key.key_mask=2;
  assert(pick(30)==1 && choice.accepts(entries[1].bd_addr) &&
         choice.accepts(entries[1].bond_key.pid_key.static_addr) && !choice.accepts(entries[0].bd_addr));
  assert(pick(20)==1 && pick(10)==0 && !choice.accepts(entries[1].bd_addr));
  entries[0].bond_key.key_mask=2;
  entries[0].bond_key.pid_key.static_addr[0]=20;
  assert(pick(30)<0 && pick(20)<0 && pick(10)<0);
  loop();
  bonds=2;
  sendLine("nav status 8");
  sendLine("nav resume "+to_string(boot)+" "+to_string(gate.token));
  assert(!pairing && !advertise && !lease.window);
  for(auto tag:{"0123456789abcdef01234568","0123456789abcdef01234567x","0"}){
    sendLine("nav status 9");
    sendLine("nav target "+to_string(boot)+" "+to_string(gate.token)+" "+tag);
    assert(!pairing && !advertise && !lease.window);
  }
  sendLine("nav status 10");
  sendLine("nav target "+to_string(boot)+" "+to_string(gate.token)+" 0123456789abcdef01234567");
  assert(pairing && advertise && reconnecting && lease.window);
  closeLink(); bonds=1;
  sendLine("nav status 11");
  sendLine("nav target "+to_string(boot)+" "+to_string(gate.token)+" 0123456789abcdef01234568");
  assert(!pairing && !advertise && !lease.window);
  sendLine("nav status 12");
  sendLine("nav target "+to_string(boot)+" "+to_string(gate.token)+" 0123456789abcdef01234567");
  assert(pairing && advertise && reconnecting && lease.window);
  closeLink();
  sendLine("nav status 1");
  assert(!lease.window && !lease.token && gate.token);
  auto request="nav resume "+to_string(boot)+" "+to_string(gate.token);
  sendLine(request);assert(pairing&&advertise);
  ready();
  if(argc==2 && !strcmp(argv[1],"--loopback")){
    // Only the normal parser processes input. The second output line is the
    // simulated receiver's keyboard trace for this one synthetic request.
    char line[256];
    while(fgets(line,sizeof line,stdin)){
      line[strcspn(line,"\r\n")]=0;
      ticks+=500;
      auto answer=sendLine(line);
      printf("%s",answer.empty()?"{}\n":answer.c_str());
      for(auto& f:recorded)if(f.id==2 && f.bytes[2])printf("%d ",int(f.bytes[2]));
      puts("");fflush(stdout);
      recorded.clear();
    }
    return 0;
  }
  for(unsigned i=1;i<=35;i++){
    auto action=next("tap 500,800,0,0,0,32,3900");
    auto receipt=sendLine(action);
    assert(receipt.find("\"accepted\":1")!=string::npos && lease.count==i);
    auto frames=recorded.size();
    assert(frames>2 && recorded[frames-2].bytes[0]==1 && recorded.back().bytes[0]==0);
    int x=0,y=0;
    for(auto& k:recorded){
      assert(k.id==1 && k.bytes.size()==4);
      x+=int8_t(k.bytes[1]);y+=int8_t(k.bytes[2]);
    }
    assert(x==500-3900 && y==800-3900);
    auto query="nav receipt "+to_string(boot)+" "+to_string(lease.window)+" ";
    assert(sendLine(query+to_string(i))==receipt);
    assert(sendLine(query+to_string(i-1)).empty());
    assert(sendLine(action).find("refused")!=string::npos);
    assert(recorded.size()==frames);
    recorded.clear();
  }
  puts("35 clicks, same connection, exact movement, cache and replay OK");
  for(auto bad:{"key POWER","key CTRL","type 0a","type 7f","type 6g","frame 4ab","frame 1",
                "tap 1,2,0,0,0,0,1024","wheel -13","relative 0,0","drag 20,30,-40,25,350,32,800",
                "hold 0,0,0,0,6000,24,1024","tap 4,2,0,0,0,32,8000junk","wheel 001"}){
    auto refusal=sendLine(next(bad));
    assert(refusal.find("\"type\":\"refused\"")!=string::npos &&
           refusal.find("\"seq\":36")!=string::npos);
    assert(lease.count==35 && recorded.empty());
  }
  for(int code=32;code<=126;code++){
    char input[4];snprintf(input,sizeof input,"%02x",code);
    sendLine(next("type "+string(input)));
    assert(recorded.size()==2&&recorded[0].id==2&&recorded[0].bytes[2]&&
           recorded[1].bytes==std::vector<uint8_t>(8,0));
    recorded.clear();
  }
  sendLine(next("frame 30001ff"));
  assert(recorded.size()==22 && recorded[0].bytes[2]==68 && recorded[20].bytes[2]==69);
  recorded.clear();
  sendLine(next("key BACK"));
  assert(recorded.size()==2&&recorded[0].id==3&&recorded[0].bytes[0]==0x24&&recorded[0].bytes[1]==2);
  recorded.clear();
  sendLine(next("double 100,300,0,0,0,32,1000"));
  assert(recorded[recorded.size()-4].bytes[0] && recorded[recorded.size()-2].bytes[0]);
  recorded.clear();
  sendLine(next("drag 100,400,50,-330,600,32,1000"));
  int x=0,y=0;
  for(auto& f:recorded)if(f.bytes[0]){x+=int8_t(f.bytes[1]);y+=int8_t(f.bytes[2]);}
  assert(x==50 && y==-330 && !recorded.back().bytes[0]);
  puts("malformed input, printable US keyboard, framed text, consumer keys and drag OK");
  for(int mode:{5,4,3,6}){
    string tail=",0,0,0,"+to_string(mode)+",2632";
    string origin="-179,-113";
    recorded.clear();
    uint32_t start=ticks;
    sendLine(next("point "+origin+tail));
    assert(!recorded.empty() && recorded.front().bytes[1]>0 && recorded.front().bytes[2]>0);
    int totalX=0,totalY=0;
    for(auto& frame:recorded){
      assert(frame.id==1&&!frame.bytes[0]);
      totalX+=int8_t(frame.bytes[1]);totalY+=int8_t(frame.bytes[2]);
    }
    assert(totalX==2632-178 && totalY==2632-112 && ticks-start<2300);
    recorded.clear();
    assert(sendLine(next("tap "+origin+",0,0,0,"+to_string(mode==3?4:3)+",2632")).find("refused")!=string::npos);
    assert(recorded.empty());
    sendLine(next("tap "+origin+tail));
    assert(recorded.size()==2 && recorded[0].bytes[0] && !recorded[1].bytes[0]);
  }
  recorded.clear();
  for(auto bad:{"point -4,5,0,0,0,2,640","point 1,2,0,0,0,7,640","point -2402,10,0,0,0,3,4000",
                "drag -1,1,3,0,250,4,1024","point -1,0,0,0,0,3,101"}){
    assert(sendLine(next(bad)).find("refused")!=string::npos && recorded.empty());
  }
  sendLine(next("point -1,1,0,0,0,4,1024"));
  recorded.clear();
  sendLine(next("drag -1,1,-100,50,310,4,1024"));
  int dragX=0,dragY=0;
  for(auto& frame:recorded)if(frame.bytes[0]){dragX+=int8_t(frame.bytes[1]);dragY+=int8_t(frame.bytes[2]);}
  assert(dragX==-100 && dragY==50 && !recorded.back().bytes[0]);
  recorded.clear();
  const string point="point 60,200,0,0,0,2,1024",click="tap 60,200,0,0,0,2,1024";
  assert(sendLine(next(click)).find("refused")!=string::npos && recorded.empty());
  sendLine(next(point));
  assert(recorded.size()>100);
  for(auto& f:recorded)assert(f.id==1 && !f.bytes[0]);
  recorded.clear();
  assert(sendLine(next("tap 61,200,0,0,0,2,1024")).find("refused")!=string::npos && recorded.empty());
  sendLine(next(click));
  assert(recorded.size()==2 && recorded[0].bytes[0] && !recorded[0].bytes[1] &&
         !recorded[0].bytes[2] && recorded[1].bytes==std::vector<uint8_t>(4,0));
  sendLine(next(point));
  recorded.clear();ticks+=7200;
  assert(sendLine(next(click)).find("refused")!=string::npos && recorded.empty());
  sendLine(next(point));
  sendLine(next("wheel 1"));
  recorded.clear();
  assert(sendLine(next(click)).find("refused")!=string::npos && recorded.empty());
  recorded.clear();
  const string aim98="point -179,-113,0,0,0,98,1120",tap98="tap -179,-113,0,0,0,98,1120";
  assert(sendLine(next(tap98+",4,-7")).find("refused")!=string::npos && recorded.empty());
  sendLine(next(aim98));
  assert(!recorded.empty());
  for(auto& frame:recorded)assert(!frame.bytes[0]);
  recorded.clear();
  for(string bad:{tap98,tap98+",113,0",tap98+",1,-113",aim98+",0,0",
                  string("tap -179,-114,0,0,0,98,1120,1,1"),string("tap 4,2,0,0,0,11,1120,0,0")}){
    assert(sendLine(next(bad)).find("refused")!=string::npos && recorded.empty());
  }
  sendLine(next(tap98+",4,-7"));
  assert(recorded.size()==4 && !recorded[0].bytes[0] && !recorded[1].bytes[0] &&
         recorded[2].bytes[0] && !recorded[3].bytes[0]);
  assert(int8_t(recorded[0].bytes[2])+int8_t(recorded[1].bytes[2])==-7);
  recorded.clear();
  auto early=[&](){
    sendLine("nav status 125");
    assert(!lease.token && lease.aimToken);
    return "nav act "+to_string(boot)+" "+to_string(lease.window)+" "+to_string(lease.aimToken)+" "+
           to_string(lease.count+1)+" ";
  };
  for(string bad:{string("key HOME"),string("tap 0,0,0,0,0,11,640"),string("point 10,20,0,0,0,4,640")}){
    assert(sendLine(early()+bad).find("refused")!=string::npos && recorded.empty());
  }
  auto earlyAim=early()+aim98;
  sendLine(earlyAim);
  assert(!recorded.empty());
  for(auto& r:recorded)assert(!r.bytes[0]);
  recorded.clear();
  sendLine("nav status 126");
  assert(!lease.token && !lease.aimToken);
  assert(sendLine(earlyAim).find("refused")!=string::npos && recorded.empty());
  sendLine(next(tap98+",0,0"));
  assert(recorded.size()==2);
  recorded.clear();
  assert(sendLine(next(tap98+",4,-7")).find("refused")!=string::npos && recorded.empty());
  auto hold=next("hold 0,0,0,0,800,32,800");
  pressAt=ticks+200;
  auto failed=sendLine(hold);
  assert(failed.find("\"accepted\":0")!=string::npos&&gate.held&&!lease.window);
  assert(recorded[recorded.size()-2].bytes[0]==1 && recorded.back().bytes[0]==0);
  pressAt=0;
  loop();ticks+=60;loop();pressed=false;loop();ticks+=60;loop();
  sendLine("nav status 3");assert(gate.held && !gate.token);
  sendLine("nav stop");assert(gate.held);
  press();assert(!gate.held && !advertise);
  sendLine(request);assert(!advertise);
  press();ready();
  recorded.clear();
  failAt=1;
  auto key=next("key TAB");
  assert(sendLine(key).find("\"accepted\":0")!=string::npos);
  assert(recorded.size()==2 && !linked && recorded.back().bytes==std::vector<uint8_t>(8,0));
  puts("BOOT during long press, release, stale reconnect and failed press OK");
}
