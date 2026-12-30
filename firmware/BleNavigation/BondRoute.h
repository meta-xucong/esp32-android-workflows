#pragma once
#include <stdint.h>
#include <string.h>

namespace BondRoute {
struct Peer {
  uint8_t address[6]={}, identity[6]={};
  bool hasIdentity=false;
  bool accepts(const uint8_t* addr) const {
    return !memcmp(address,addr,6) || (hasIdentity && !memcmp(identity,addr,6));
  }
};

// A phone can report its stable identity address while Bluedroid indexes
// the same enrollment by a private connection address. Only take an
// identity explicitly present in that record. Never combine two records.
template<class Record,class Matches>
int find(const Record* devices,int n,int identityFlag,bool targeted,Matches matches,Peer& out){
  if(n<1 || n>8 || (!targeted && n!=1))return -1;
  int index=-1;
  Peer chosen;
  for(int i=0;i<n;++i){
    Peer candidate;
    memcpy(candidate.address,devices[i].bd_addr,6);
    const auto& info=devices[i].bond_key;
    if(info.key_mask & identityFlag){
      const uint8_t zero[6]={},ones[6]={255,255,255,255,255,255};
      const auto* identity=info.pid_key.static_addr;
      if(memcmp(identity,zero,6)&&memcmp(identity,ones,6)){
        candidate.hasIdentity=true;
        memcpy(candidate.identity,identity,6);
      }
    }
    if(targeted && !matches(candidate.address) &&
       !(candidate.hasIdentity && matches(candidate.identity)))continue;
    if(index!=-1)return -1;
    index=i;chosen=candidate;
  }
  if(index!=-1){
    for(int i=0;i<n;++i){
      if(i==index)continue;
      const auto& info=devices[i].bond_key;
      if(chosen.accepts(devices[i].bd_addr) ||
          ((info.key_mask & identityFlag) && chosen.accepts(info.pid_key.static_addr)))return -1;
    }
    out=chosen;
  }
  return index;
}
}
