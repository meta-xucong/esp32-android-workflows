#pragma once
#include <stdint.h>
#include <string.h>

// Named, bounded operations. No host-supplied HID reports.
namespace Hid {
enum Port { Mouse=1, Keyboard=2, Consumer=3 };
struct Command {
  const char *op=nullptr;
  int x=0,y=0,dx=0,dy=0,ms=0,step=0,edge=0;
  int trimX=0,trimY=0;
  uint8_t key=0,mod=0;
  uint16_t usage=0;
  uint8_t text[16]={};
  int length=0,frame=-1;
};
inline int magnitude(int x){return x<0?-x:x;}
// Modes 3..6 use the nearest corner. A negative axis encodes distance
// from the far edge as -1-distance, including the very last pixel.
inline bool corners(int step){return step>=3 && step<=6;}
// Single, ticketed corner-to-target gestures. Never arm the old split latch.
inline bool rapid(int step){return step>=8 && step<=11;}
inline bool guided(int step){return step==98;}
inline bool split(int step){return step==2 || corners(step) || guided(step);}
inline int distanceFromEdge(int x){return x<0?-x-1:x;}
inline bool validAxis(int x,int delta,int edge){
  int distance=distanceFromEdge(x);
  int end=distance+(x<0?-delta:delta);
  return distance<=2400 && distance<=edge && end>=0 && end<=edge;
}
inline int hexDigit(char c){
  if(c>='0'&&c<='9')return c-'0';
  if(c>='a'&&c<='f')return c-'a'+10;
  return -1;
}
inline bool numbers(const char* s,int *v,int n){
  for(int i=0;i<n;i++){
    bool sign=*s=='-';if(sign)s++;
    if(*s<'0'||*s>'9'||(*s=='0'&&(sign||(s[1]>='0'&&s[1]<='9'))))return false;
    int val=0;
    while(*s>='0'&&*s<='9'){
      val=val*10+*s++-'0';
      if(val>8192)return false;
    }
    v[i]=sign?-val:val;
    if(*s!=(i+1==n?'\0':','))return false;
    s++;
  }
  return true;
}
inline bool parse(const char *op,const char *payload,Command& a){
  a=Command{};a.op=op;
  if(!strcmp(op,"key")){
    static const struct {const char* name;uint8_t key,mod;} keys[]={
      {"UP",82,0},{"DOWN",81,0},{"LEFT",80,0},{"RIGHT",79,0},
      {"PAGE_UP",75,0},{"PAGE_DOWN",78,0},{"MOVE_HOME",74,0},{"MOVE_END",77,0},
      {"TAB",43,0},{"PREV_TAB",43,2},{"SPACE",44,0},{"ESCAPE",41,0},
      {"DEL",42,0},{"FORWARD_DEL",76,0},{"SHIFT_LEFT",0,2},{"ENTER",40,0}
    };
    for(auto& k:keys)if(!strcmp(k.name,payload)){a.key=k.key;a.mod=k.mod;return true;}
    if(!strcmp(payload,"BACK"))a.usage=0x224;
    if(!strcmp(payload,"HOME"))a.usage=0x223;
    if(!strcmp(payload,"MEDIA_PAUSE"))a.usage=0xb1;
    return a.usage!=0;
  }
  if(!strcmp(op,"type")||!strcmp(op,"frame")){
    if(!strcmp(op,"frame")){
      if(*payload<'0'||*payload>'3')return false;
      a.frame=*payload++-'0';
    }
    size_t len=strlen(payload);
    if(!len||len>32||(len&1))return false;
    for(size_t i=0;i<len;i+=2){
      int h=hexDigit(payload[i]),l=hexDigit(payload[i+1]);
      if(h<0||l<0)return false;
      int c=h*16+l;
      if(a.frame<0&&(c<32||c>126))return false;
      a.text[a.length++]=uint8_t(c);
    }
    return true;
  }
  int v[9]={};
  if(!strcmp(op,"wheel")){
    if(!numbers(payload,v,1)||!v[0]||magnitude(v[0])>12)return false;
    a.dy=v[0];return true;
  }
  if(!strcmp(op,"relative")){
    if(!numbers(payload,v,2)||(!v[0]&&!v[1])||magnitude(v[0])>2048||magnitude(v[1])>2048)return false;
    a.dx=v[0];a.dy=v[1];a.step=32;return true;
  }
  bool trimmed=numbers(payload,v,9);
  if(!trimmed && !numbers(payload,v,7))return false;
  a.x=v[0];a.y=v[1];a.dx=v[2];a.dy=v[3];a.ms=v[4];a.step=v[5];a.edge=v[6];
  if(trimmed!=(guided(a.step) && strcmp(op,"point")!=0))return false;
  if(a.edge<320||(!split(a.step) && !rapid(a.step) && (a.step<12 || a.step>96)))return false;
  if(guided(a.step)){
    // Approach is in fast counts. Corrections and held travel are in
    // independent units, never add them to a fast corner distance.
    if(!validAxis(a.x,0,a.edge)||!validAxis(a.y,0,a.edge)||
       magnitude(a.dx)>a.edge||magnitude(a.dy)>a.edge||
       magnitude(v[7])>112||magnitude(v[8])>112)return false;
    a.trimX=v[7];a.trimY=v[8];
  } else if(corners(a.step)||rapid(a.step)){
    if(!validAxis(a.x,a.dx,a.edge)||!validAxis(a.y,a.dy,a.edge))return false;
  } else if(a.x<0||a.y<0||a.x>a.edge||a.y>a.edge||
            a.x+a.dx<0||a.x+a.dx>a.edge||a.y+a.dy<0||a.y+a.dy>a.edge||
            (a.x>a.y?a.x:a.y)>(a.step==2?2400:a.step*240))return false;
  if(!strcmp(op,"drag"))return (a.dx||a.dy)&&a.ms>=80&&a.ms<=1800;
  if(a.dx||a.dy)return false;
  if(!strcmp(op,"hold"))return a.ms>=350&&a.ms<=1800;
  return a.ms==0&&(!strcmp(op,"point")||!strcmp(op,"tap")||!strcmp(op,"double"));
}
inline void printable(uint8_t c,uint8_t& key,uint8_t& mod){
  mod=0;
  if(c>='A'&&c<='Z'){mod=2;c+=32;}
  if(c>='a'&&c<='z'){key=4+c-'a';return;}
  static const char normal[]="1234567890 -=[]\\;'\x60,./";
  static const char shifted[]="!@#$%^&*() _+{}|:\"~<>?";
  static const uint8_t codes[]={30,31,32,33,34,35,36,37,38,39,44,45,46,47,48,49,51,52,53,54,55,56};
  const char *p=strchr(normal,c);
  if(p){key=codes[p-normal];return;}
  mod=2;key=codes[strchr(shifted,c)-shifted];
}

// A failed press may have reached the device. Attempt a release on the
// original connection even during cancellation.
template<class Driver>
bool press(Driver& d,Port port,uint8_t* value,int ms){
  bool ok=d.write(port,value,false)&&d.wait(ms);
  uint8_t zero[8]={};
  bool released=d.write(port,zero,true);
  return ok&&released;
}
template<class Driver>
bool motion(Driver& d,int dx,int dy,int step,int duration,bool down,int interval=0,bool radial=false){
  int longest=magnitude(dx)>magnitude(dy)?magnitude(dx):magnitude(dy);
  int count=(longest+step-1)/step;
  // Keep diagonal and axial motion at the same speed. All inputs are
  // bounded before execution; the longest rapid axis is 2400 counts.
  if(radial)while(count*step*count*step<dx*dx+dy*dy)++count;
  if(duration/14>count)count=duration/14;
  int x=0,y=0;
  for(int i=1;i<=count;i++){
    int px=dx*i/count,py=dy*i/count;
    uint8_t r[8]={uint8_t(down),uint8_t(px-x),uint8_t(py-y)};
    int ms=duration?duration*i/count-duration*(i-1)/count:(interval?interval:(step==2?14:6));
    if(!d.write(Mouse,r,false)||!d.wait(ms))return false;
    x=px;y=py;
  }
  return true;
}
template<class Driver>
bool position(Driver& d,const Command& a){
  const int sx=a.x<0?-1:1,sy=a.y<0?-1:1;
  int x=sx*distanceFromEdge(a.x),y=sy*distanceFromEdge(a.y);
  if(rapid(a.step)||guided(a.step)){
    static const uint8_t rates[]={9,12,16,24};
    return motion(d,-sx*a.edge,-sy*a.edge,120,0,false) && d.wait(110) &&
           motion(d,x,y,guided(a.step)?24:rates[a.step-8],0,false,8,true) && d.wait(24);
  }
  if(!motion(d,-sx*a.edge,-sy*a.edge,120,0,false)||!d.wait(150))return false;
  // Stay below the measured velocity threshold. Finish the last eight
  // counts at fine speed. Mode 6 retains the original precision cadence.
  int span=magnitude(x)>magnitude(y)?magnitude(x):magnitude(y);
  int bulk=span>8?span-8:0;
  int bx=bulk?x*bulk/span:0,by=bulk?y*bulk/span:0;
  int step=a.step==6?2:a.step;
  int ms=a.step==6?14:(a.step==3?10:8);
  return motion(d,bx,by,step,0,false,ms) &&
         motion(d,x-bx,y-by,2,0,false) && d.wait(28);
}
template<class Driver>
bool perform(Driver& d,const Command& a){
  if(a.frame>=0){
    // F11 begins, F12 ends. F1..F10 represent decimal digits 0..9.
    // Only the selected PhoneFlow IME decodes these physical events.
    auto symbol=[&d](int value){
      uint8_t r[8]={0,0,uint8_t(58+value)};
      return press(d,Keyboard,r,13)&&d.wait(11);
    };
    if((a.frame&1)&&!symbol(10))return false;
    for(int i=0;i<a.length;i++){
      int value=a.text[i];
      if(!symbol(value/100)||!symbol((value/10)%10)||!symbol(value%10))return false;
    }
    return !(a.frame&2)||symbol(11);
  }
  if(a.length){
    for(int i=0;i<a.length;i++){
      uint8_t r[8]={};printable(a.text[i],r[2],r[0]);
      if(!press(d,Keyboard,r,18)||!d.wait(14))return false;
    }
    return true;
  }
  if(a.usage){
    uint8_t r[8]={uint8_t(a.usage),uint8_t(a.usage>>8)};
    return press(d,Consumer,r,38);
  }
  if(a.key||a.mod){
    uint8_t r[8]={a.mod,0,a.key};
    return press(d,Keyboard,r,38);
  }
  if(!strcmp(a.op,"wheel")){
    uint8_t r[8]={0,0,0,uint8_t(a.dy)};
    return press(d,Mouse,r,28);
  }
  if(!strcmp(a.op,"relative"))return motion(d,a.dx,a.dy,a.step,0,false);
  // Anchor at the top left. Use the host's calibrated travel for this display.
  // Fine mode stops at the destination. A separate, matching next
  // sequence presses there, without another accelerated movement.
  if((corners(a.step)||guided(a.step)) && !strcmp(a.op,"point"))return position(d,a);
  if(guided(a.step) && (a.trimX||a.trimY)){
    if(!motion(d,a.trimX,a.trimY,5,0,false,8,true)||!d.wait(20))return false;
  }
  if(rapid(a.step)){
    if(!position(d,a))return false;
  } else if(!split(a.step)||(!strcmp(a.op,"point") && a.step==2)){
    if(!motion(d,-a.edge,-a.edge,120,0,false)||!d.wait(a.step==2?150:45)||
       !motion(d,a.x,a.y,a.step,0,false)||!d.wait(28))return false;
  }
  if(!strcmp(a.op,"point"))return true;
  uint8_t down[8]={1},zero[8]={};
  if(!strcmp(a.op,"drag")){
    bool ok=d.write(Mouse,down,false)&&d.wait(34)&&motion(d,a.dx,a.dy,96,a.ms,true);
    bool released=d.write(Mouse,zero,true);
    return ok&&released;
  }
  if(!press(d,Mouse,down,a.ms?a.ms:45))return false;
  return strcmp(a.op,"double")|| (d.wait(75)&&press(d,Mouse,down,45));
}
}
