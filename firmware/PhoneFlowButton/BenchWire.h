#pragma once
#include <stdint.h>
#include <string.h>

struct BenchRequest {
  enum Kind {Invalid, Info, Diag, BleDiag, HidDiag, AdvDiag, SubscriptionDiag, BeginObserve, BeginExecute, Prepare, Execute, Cancel, Status};
  Kind kind=Invalid;uint32_t command=0,window=0,session=0,query=0;
};
inline bool benchHex(const char* s,uint32_t& value){
  if(!s||strlen(s)!=8)return false;
  value=0;
  for(int i=0;i<8;++i){char c=s[i];uint8_t n;
    if(c>='0'&&c<='9')n=c-'0';else if(c>='a'&&c<='f')n=c-'a'+10;else return false;
    value=(value<<4)|n;
  }
  return value!=0;
}
inline bool benchWindow(const char* s,uint32_t& v){
  if(!s||!*s||strlen(s)>4)return false;v=0;
  for(;*s;s++){if(*s<'0'||*s>'9')return false;v=v*10+*s-'0';}
  return v>0&&v<=1500;
}
inline BenchRequest benchParse(char* line,const char* board,uint32_t boot,uint32_t session){
  BenchRequest out;
  if(!line||!board)return out;

  // Fixed ASCII request grammar; no raw reports, coordinates, strings or jobs.
  char* tok[9]={};int n=0;
  char* current=line;
  while(*current){
    if(n==9)return out;
    if(*current==' ')return out; // leading/repeated/trailing delimiters are malformed
    tok[n++]=current;
    while(*current&&*current!=' '){if(*current<33||*current>126)return out;++current;}
    if(*current){*current++=0;if(!*current)return out;}
  }
  if(n==3&&!strcmp(tok[0],"v2")&&benchHex(tok[2],out.query)){
    if(!strcmp(tok[1],"info"))out.kind=BenchRequest::Info;
    else if(!strcmp(tok[1],"diag"))out.kind=BenchRequest::Diag;
    else if(!strcmp(tok[1],"ble"))out.kind=BenchRequest::BleDiag;
    else if(!strcmp(tok[1],"hid"))out.kind=BenchRequest::HidDiag;
    else if(!strcmp(tok[1],"adv"))out.kind=BenchRequest::AdvDiag;
    else if(!strcmp(tok[1],"sub"))out.kind=BenchRequest::SubscriptionDiag;
    return out;
  }
  if(n==4&&!strcmp(tok[0],"v2")&&!strcmp(tok[1],"begin")&&benchHex(tok[2],out.query)){
    if(!strcmp(tok[3],"observe"))out.kind=BenchRequest::BeginObserve;
    else if(!strcmp(tok[3],"execute"))out.kind=BenchRequest::BeginExecute;
    return out;
  }
  uint32_t b=0,s=0,c=0,w=0;
  if(n<7||strcmp(tok[0],"v2")||strcmp(tok[2],board)||!benchHex(tok[3],b)||b!=boot
      ||!benchHex(tok[4],s)||s!=session||strcmp(tok[5],"1")||!benchHex(tok[6],c))return out;
  if(n==8&&!strcmp(tok[1],"prepare")&&benchWindow(tok[7],w))out.kind=BenchRequest::Prepare;
  else if(n==7&&!strcmp(tok[1],"execute"))out.kind=BenchRequest::Execute;
  else if(n==7&&!strcmp(tok[1],"cancel"))out.kind=BenchRequest::Cancel;
  else if(n==7&&!strcmp(tok[1],"status"))out.kind=BenchRequest::Status;
  else return out;
  out.command=c;out.window=w;out.session=s;
  return out;
}
