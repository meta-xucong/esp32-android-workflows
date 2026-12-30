// Completely offline test stand. No COM access or radio code.
#pragma once
#include <atomic>
#include <cassert>
#include <cstring>
#include <cstdio>
#include <cstdint>
#include <string>
#include <vector>
#include <cstdarg>
#include "BenchButton.h"
#include "BenchBleDiag.h"
using std::string;
static uint32_t ticks=100, boot=34512, random_number=2048;
static char board[]="001122334455";
static bool pressed=false, bootReady=true, advertise=false;
static const int HIGH=1, LOW=0, ESP_GATT_IF_NONE=255, ESP_OK=0;
static uint32_t millis(){ return ticks; }
static uint32_t pressAt=0;
static void delay(int n){ ticks+=n; if(pressAt && ticks>=pressAt)pressed=true; }
static int digitalRead(int){return pressed ? LOW : HIGH;}
static uint32_t nonce(){ return ++random_number; }
static std::atomic<bool> pairing{false},linked{false},invalidated{false};
static std::atomic<uint16_t> connection{3},gattIf{2};
static std::atomic<uint32_t> pairUntil{0};
static BenchButton button;
static bool permitted(){return linked && !invalidated;}
static bool pointerAdvReady(){return true;}
static void startPointerAdvertising(){advertise=true;}
static void stopPointerAdvertising(){advertise=false;}
struct FakeServer{
    int getConnectedCount(){return linked?1:0;}
    void disconnect(uint16_t){linked=false;}
} stubserver;
auto *server=&stubserver;
struct Channel{int id;int getHandle(){return id;}};
Channel m{1},k{2},c{3};
auto *consumerInput=&c, *keyboardInput=&k, *input=&m;
struct SubscriptionState{BenchSubscription observed;bool ready=false,iface=true,valid=true;};
BenchSubscription mouseSubscription,keyboardSubscription,consumerSubscription;
SubscriptionState subscriptionStateFor(BenchSubscription &s, Channel*){
  return {s,s.ready(permitted(),true,true)};
}
SubscriptionState subscriptionState(){return subscriptionStateFor(mouseSubscription,input);}
struct FakeSerial{
    string incoming,output;
    bool available(){return !incoming.empty();}
    char peek(){return incoming.front();}
    char read(){char c=incoming.front();incoming.erase(0,1);return c;}
    void println(const char* s){output=s;output+='\n';}
    void printf(const char* fmt,...){
        char buf[600];va_list a;va_start(a,fmt);vsnprintf(buf,sizeof buf,fmt,a);va_end(a);output+=buf;
    }
} Serial;
struct Frame {int id;std::vector<uint8_t> bytes;};
std::vector<Frame> recorded;
int failAt=0;
int esp_ble_gatts_send_indicate(int iface,int conn,int id,uint16_t n,uint8_t *p,bool confirmed){
    assert(iface==2 && conn==3 && !confirmed && permitted());
    recorded.push_back({id,{p,p+n}});
    return recorded.size()==failAt ? -1 : 0;
}

static std::atomic<bool> reconnecting{false};
static int bonds=1;
static bool selectBond(const char* tag){return tag?(bonds==1||bonds==2)&&!strcmp(tag,"0123456789abcdef01234567"):bonds==1;}
static int esp_ble_get_bond_device_num(){return bonds;}
static BenchBleDiag bleDiag;
#define portENTER_CRITICAL(...)
#define portEXIT_CRITICAL(...)
