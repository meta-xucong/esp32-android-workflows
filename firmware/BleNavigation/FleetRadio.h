#pragma once
#include "FleetCore.h"

#if !CONFIG_BT_MULTI_CONNECTION_ENBALE || CONFIG_BT_ACL_CONNECTIONS < 2 || CONFIG_BT_CTRL_BLE_MAX_ACT < 3
#error "Dual HID requires two concurrent ACL connections and an advertising activity"
#endif

// A link is identified by its authenticated peer, GATT connection AND
// generation. A recycled connection number is never proof of continuity.
struct FleetPort {
  char tag[25]={};
  BondRoute::Peer expected;
  uint8_t remote[6]={};
  BenchSubscription sub[3];
  BenchBleDiag diag;
  std::atomic<uint16_t> conn{0xffff},iface{0xffff};
  std::atomic<uint32_t> generation{0},changes{0},until{0};
  std::atomic<bool> pending{false},secure{false},failed{false},permit{false},fresh{false};
  std::atomic<bool> cancel{false},done{false},sent{false};
  std::atomic<bool> congested{false};
  std::atomic<uint32_t> stalls{0};
  // Published by the worker before done, read only after the job stops.
  Fleet::Flow flow;
  int32_t lastError=0;
  uint32_t elapsed=0;
  unsigned cause=0;
  uint32_t connectedAt=0,observed=0,retryAt=0,nextVerify=0;
  bool busy=false,closing=false;
  Fleet::Session session;
  Fleet::Job job;
  TaskHandle_t worker=nullptr;
  bool connected()const{return conn.load()!=0xffff;}
  bool usable()const{return connected() && iface.load()!=0xffff && permit.load() && !failed.load();}
  bool waiting(uint32_t now)const{return pending.load() && int32_t(until.load()-now)>0;}
};
static FleetPort lanes[Fleet::capacity];
static std::atomic<bool> panicStop{false};
static volatile int physical=-1;
static int standby=-1;
static uint32_t physicalUntil=0;
static uint32_t nextAdvert=0;
static bool fleetTasks();
static int byConn(uint16_t id){
  if(id!=0xffff)for(int i=0;i<Fleet::capacity;++i)if(lanes[i].conn.load()==id)return i;
  return -1;
}
static bool handshake(){
  for(auto& p:lanes)if(p.connected()&&!p.failed&&!p.secure)return true;
  return false;
}

class ServerEvents: public BLEServerCallbacks {
  void onConnect(BLEServer* s,esp_ble_gatts_cb_param_t* e) override {
    const uint32_t now=millis();
    const auto addr=e->connect.remote_bda;
    const uint16_t id=e->connect.conn_id;
    int choice=-1;
    portENTER_CRITICAL(&bleDiagMux);
    advDiag.connected();
    if(pairing.exchange(false)&&!panicStop && !handshake() && byConn(id)<0){
      uint8_t known=0,enrolling=0;
      for(int i=0;i<Fleet::capacity;++i){
        auto& p=lanes[i];
        if(!p.waiting(now)||p.connected()||p.failed)continue;
        if(p.fresh)enrolling|=1u<<i;
        else if(p.expected.accepts(addr))known|=1u<<i;
      }
      choice=Fleet::arrival(known,enrolling);
    }
    if(choice>=0){
      auto& p=lanes[choice];
      p.pending=false;p.secure=false;p.permit=false;p.congested=false;
      memcpy(p.remote,addr,6);p.connectedAt=now;
      for(auto& c:p.sub)c.resetLink();
      ++p.generation;++p.changes;
      p.iface=0xffff;p.conn=id;
      p.diag.connected(BenchBleDiag::Accepted);
    }else{
      for(auto& p:lanes)if(p.waiting(now))p.diag.connected(BenchBleDiag::NotBonded);
    }
    portEXIT_CRITICAL(&bleDiagMux);
    if(choice<0){s->disconnect(id);return;}
    // Do not let the Arduino global handler initiate encryption for an
    // unmatched central. Each selected connection must authenticate below.
    auto rc=esp_ble_set_encryption(e->connect.remote_bda,ESP_BLE_SEC_ENCRYPT);
    if(rc!=ESP_OK)lanes[choice].failed=true;
  }
  void onDisconnect(BLEServer*,esp_ble_gatts_cb_param_t* e) override {
    if(!e)return;
    portENTER_CRITICAL(&bleDiagMux);
    int i=byConn(e->disconnect.conn_id);
    if(i>=0){
      auto& p=lanes[i];
      p.permit=false;p.secure=false;p.cancel=true;p.failed=true;p.congested=false;
      p.conn=0xffff;p.iface=0xffff;
      ++p.generation;
      p.diag.disconnected(e->disconnect.reason);
    }
    portEXIT_CRITICAL(&bleDiagMux);
  }
};
class SecurityEvents: public BLESecurityCallbacks {
  void reject(){
    for(auto& p:lanes)if(p.connected()&&!p.secure)p.failed=true;
  }
  uint32_t onPassKeyRequest()override{reject();return 0;}
  void onPassKeyNotify(uint32_t)override{reject();}
  bool onConfirmPIN(uint32_t)override{reject();return false;}
  bool onSecurityRequest()override{return !panicStop&&handshake();}
  void onAuthenticationComplete(esp_ble_auth_cmpl_t v)override{
    portENTER_CRITICAL(&bleDiagMux);
    for(auto& p:lanes){
      if(!p.connected()||memcmp(p.remote,v.bd_addr,6))continue;
      bool mode=(v.auth_mode&ESP_LE_AUTH_REQ_SC_BOND)==ESP_LE_AUTH_REQ_SC_BOND;
      bool verified=v.success && mode && !panicStop && !p.failed;
      p.diag.authentication(!v.success?BenchBleDiag::StackFailure:verified?BenchBleDiag::Verified:
        BenchBleDiag::ModeRejected,v.success?(uint8_t)v.auth_mode:0,v.success?0:(uint8_t)v.fail_reason);
      if(!verified){p.permit=false;p.failed=true;}
      p.secure=verified;
      break;
    }
    portEXIT_CRITICAL(&bleDiagMux);
  }
};
static void captureInterface(esp_gatts_cb_event_t event,esp_gatt_if_t iface,esp_ble_gatts_cb_param_t* e){
  if(e&&event==ESP_GATTS_CONGEST_EVT){
    int i=byConn(e->congest.conn_id);
    if(i>=0&&lanes[i].iface==iface){
      auto& p=lanes[i];
      p.congested=e->congest.congested;
      if(p.congested)++p.stalls;
    }
    return;
  }
  if(!e || (event!=ESP_GATTS_CONNECT_EVT && event!=ESP_GATTS_WRITE_EVT))return;
  int i=byConn(event==ESP_GATTS_CONNECT_EVT?e->connect.conn_id:e->write.conn_id);
  if(i<0)return;
  auto& p=lanes[i];
  if(event==ESP_GATTS_CONNECT_EVT){p.iface=iface;return;}
  if(p.iface!=iface)return;
  // BLE2902 in the Arduino layer is shared. Track actual CCCD writes by
  // connection. Never borrow the last value written by the other phone.
  BLECharacteristic* channels[]={input,keyboardInput,consumerInput};
  for(int j=0;j<3;++j){
    auto* d=channels[j]?channels[j]->getDescriptorByUUID(BLEUUID((uint16_t)0x2902)):nullptr;
    if(!d||d->getHandle()!=e->write.handle)continue;
    portENTER_CRITICAL(&bleDiagMux);
    p.sub[j].written(e->write.value,e->write.len,e->write.offset,e->write.is_prep);
    ++p.changes;
    portEXIT_CRITICAL(&bleDiagMux);
  }
}
