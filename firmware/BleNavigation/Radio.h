// Standalone S3 build. Reuse the M85 composite descriptor and encrypted
// BLE radio lifecycle (38e4cbf), independent of the normal BOOT firmware.
#pragma once
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEHIDDevice.h>
#include <BLESecurity.h>
#include <esp_random.h>
#include <esp_task_wdt.h>
#include <esp_bt.h>
#include <esp_bt_main.h>
#include <mbedtls/sha256.h>
#include "BondRoute.h"
#include <atomic>
#include "BenchButton.h"
#include "BenchAdvDiag.h"
#include "BenchBleDiag.h"

// Stable public name already enrolled in the on-device, address-bound scanner.
#define BENCH_BLE_NAME "PhoneFlow Bench Pointer"
static BLEServer* server=nullptr;
static BLECharacteristic *input=nullptr, *keyboardInput=nullptr, *consumerInput=nullptr;
#ifndef PHONEFLOW_FLEET
static BenchSubscription subscription,keyboardSubscription,consumerSubscription;
#endif
static BenchAdvDiag advDiag;
static BenchBleDiag bleDiag;
static BenchButton button;
static portMUX_TYPE bleDiagMux=portMUX_INITIALIZER_UNLOCKED;
#ifndef PHONEFLOW_FLEET
static std::atomic<uint16_t> connection{0xffff},gattIf{ESP_GATT_IF_NONE};
static std::atomic<bool> linked{false},authenticated{false},pairing{false},invalidated{false};
static std::atomic<uint32_t> pairUntil{0};
static portMUX_TYPE peerMux=portMUX_INITIALIZER_UNLOCKED;
static uint8_t peer[6]={};
static BondRoute::Peer bondedPeer;
static std::atomic<bool> reconnecting{false};
#else
static std::atomic<bool> pairing{false};
#endif
// Select exactly one enrolled peer. A selector only routes a reconnect;
// encrypted link authentication remains mandatory. No address is logged.
static bool lookupBond(const char* tag,BondRoute::Peer& chosen){
  const int total=esp_ble_get_bond_device_num();
  if(total<1||total>8||(!tag && total!=1))return false;
  int n=total;
  static esp_ble_bond_dev_t devices[8];
  struct ClearList { ~ClearList(){memset(devices,0,sizeof devices);} } clear;
  if(esp_ble_get_bond_device_list(&n,devices)!=ESP_OK||n!=total)return false;
  bool error=false;
  auto matches=[&](const uint8_t* addr){
    uint8_t hash[32];char hex[25];
    if(mbedtls_sha256_ret(addr,6,hash,0)!=0){error=true;return false;}
    for(int j=0;j<12;++j)snprintf(hex+j*2,3,"%02x",hash[j]);
    return !strcmp(hex,tag);
  };
  if(BondRoute::find(devices,n,ESP_LE_KEY_PID,tag!=nullptr,matches,chosen)<0 || error)return false;
  return true;
}
#ifndef PHONEFLOW_FLEET
static bool selectBond(const char* tag){
  BondRoute::Peer chosen;
  if(!lookupBond(tag,chosen))return false;
  portENTER_CRITICAL(&peerMux);bondedPeer=chosen;portEXIT_CRITICAL(&peerMux);
  return true;
}
#endif
static bool watchdogReady=false,bootReady=false;
static char board[13]={};
static uint32_t boot=0;
static constexpr uint8_t COMPOSITE_MAP[]={
  0x05,0x01,0x09,0x02,0xa1,0x01,0x85,0x01,0x09,0x01,0xa1,0x00,
  0x05,0x09,0x19,0x01,0x29,0x03,0x15,0x00,0x25,0x01,0x95,0x03,0x75,0x01,0x81,0x02,
  0x95,0x01,0x75,0x05,0x81,0x03,
  0x05,0x01,0x09,0x30,0x09,0x31,0x09,0x38,0x15,0x81,0x25,0x7f,0x75,0x08,0x95,0x03,0x81,0x06,0xc0,0xc0,
  0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x02,
  0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x08,0x81,0x02,
  0x95,0x01,0x75,0x08,0x81,0x01,
  0x95,0x06,0x75,0x08,0x15,0x00,0x25,0x73,0x05,0x07,0x19,0x00,0x29,0x73,0x81,0x00,0xc0,
  // Consumer control for Home, Back and Pause. Existing report IDs stay unchanged.
  0x05,0x0c,0x09,0x01,0xa1,0x01,0x85,0x03,0x15,0x00,0x26,0x24,0x02,0x19,0x00,
  0x2a,0x24,0x02,0x75,0x10,0x95,0x01,0x81,0x00,0xc0
};
static uint8_t mapBytes[sizeof COMPOSITE_MAP];
static uint8_t benchAdvData[]={2,0x01,0x06,3,0x03,0x12,0x18,3,0x19,0xc0,0x03};
static uint8_t benchScanData[sizeof(BENCH_BLE_NAME)+1]={};
static esp_ble_adv_params_t benchAdvParams={};
static_assert(sizeof(benchAdvData)<=31&&sizeof(benchScanData)<=31,"legacy advertising capacity");
static void advGap(esp_gap_ble_cb_event_t event,esp_ble_gap_cb_param_t* p){
  if(!p)return;
  portENTER_CRITICAL(&bleDiagMux);
  switch(event){
    case ESP_GAP_BLE_ADV_DATA_RAW_SET_COMPLETE_EVT:advDiag.advStatus=p->adv_data_raw_cmpl.status;break;
    case ESP_GAP_BLE_SCAN_RSP_DATA_RAW_SET_COMPLETE_EVT:advDiag.rspStatus=p->scan_rsp_data_raw_cmpl.status;break;
    case ESP_GAP_BLE_ADV_START_COMPLETE_EVT:advDiag.started(p->adv_start_cmpl.status);if(p->adv_start_cmpl.status!=ESP_BT_STATUS_SUCCESS)pairing=false;break;
    case ESP_GAP_BLE_ADV_STOP_COMPLETE_EVT:advDiag.stopped(p->adv_stop_cmpl.status);break;
    default:break;
  }
  portEXIT_CRITICAL(&bleDiagMux);
}
static void configurePointerAdvertising(){
  // Configure only; no radio advertisement starts at boot.
  benchScanData[0]=sizeof(BENCH_BLE_NAME);benchScanData[1]=0x09;
  memcpy(benchScanData+2,BENCH_BLE_NAME,sizeof(BENCH_BLE_NAME)-1);
  benchAdvParams.adv_int_min=0x20;benchAdvParams.adv_int_max=0x40;
  benchAdvParams.adv_type=ADV_TYPE_IND;benchAdvParams.own_addr_type=BLE_ADDR_TYPE_PUBLIC;
  benchAdvParams.peer_addr_type=BLE_ADDR_TYPE_PUBLIC;benchAdvParams.channel_map=ADV_CHNL_ALL;
  benchAdvParams.adv_filter_policy=ADV_FILTER_ALLOW_SCAN_ANY_CON_ANY;
  BLEDevice::setCustomGapHandler(advGap);
  auto a=esp_ble_gap_config_adv_data_raw(benchAdvData,sizeof(benchAdvData));
  auto r=esp_ble_gap_config_scan_rsp_data_raw(benchScanData,sizeof(benchScanData));
  portENTER_CRITICAL(&bleDiagMux);advDiag.advRc=a;advDiag.rspRc=r;portEXIT_CRITICAL(&bleDiagMux);
}
static bool pointerAdvReady(){portENTER_CRITICAL(&bleDiagMux);bool ready=advDiag.canStart();portEXIT_CRITICAL(&bleDiagMux);return ready;}
static void startPointerAdvertising(){
  portENTER_CRITICAL(&bleDiagMux);advDiag.beginStart();portEXIT_CRITICAL(&bleDiagMux);
  auto rc=esp_ble_gap_start_advertising(&benchAdvParams);
  portENTER_CRITICAL(&bleDiagMux);advDiag.startReturned(rc);portEXIT_CRITICAL(&bleDiagMux);
  if(rc!=ESP_OK)pairing=false;
}
static void stopPointerAdvertising(){
  portENTER_CRITICAL(&bleDiagMux);bool stop=advDiag.canStop();if(stop)advDiag.beginStop();portEXIT_CRITICAL(&bleDiagMux);
  if(!stop)return;
  auto rc=esp_ble_gap_stop_advertising();
  portENTER_CRITICAL(&bleDiagMux);advDiag.stopReturned(rc);portEXIT_CRITICAL(&bleDiagMux);
}
static uint32_t nonce(){uint32_t x=esp_random();return x?x:1;}
#ifdef PHONEFLOW_FLEET
#include "FleetRadio.h"
#else
static bool permitted(){return bootReady&&watchdogReady&&linked.load()&&authenticated.load()&&!invalidated.load()&&server->getConnectedCount()==1;}
class ServerEvents : public BLEServerCallbacks {
  void onConnect(BLEServer* s,esp_ble_gatts_cb_param_t* p) override {
    const bool window=pairing.exchange(false)&&(int32_t)(millis()-pairUntil.load())<0;
    portENTER_CRITICAL(&bleDiagMux);advDiag.connected();portEXIT_CRITICAL(&bleDiagMux);
    portENTER_CRITICAL(&peerMux);
    const bool expected=!reconnecting.load() || bondedPeer.accepts(p->connect.remote_bda);
    portEXIT_CRITICAL(&peerMux);
    if(!window||!expected||linked.exchange(true)){
      portENTER_CRITICAL(&bleDiagMux);
      bleDiag.connected(!window?BenchBleDiag::WindowClosed:!expected?BenchBleDiag::NotBonded:BenchBleDiag::Busy);
      portEXIT_CRITICAL(&bleDiagMux);
      invalidated=true;authenticated=false;s->disconnect(p->connect.conn_id);return;
    }
    portENTER_CRITICAL(&bleDiagMux);bleDiag.connected(BenchBleDiag::Accepted);subscription.resetLink();
    keyboardSubscription.resetLink();consumerSubscription.resetLink();
    portEXIT_CRITICAL(&bleDiagMux);
    authenticated=false;connection=p->connect.conn_id;
    portENTER_CRITICAL(&peerMux);memcpy(peer,p->connect.remote_bda,6);portEXIT_CRITICAL(&peerMux);
    const auto result=esp_ble_set_encryption(p->connect.remote_bda,ESP_BLE_SEC_ENCRYPT);
    portENTER_CRITICAL(&bleDiagMux);bleDiag.encryption(result);portEXIT_CRITICAL(&bleDiagMux);
  }
  void onDisconnect(BLEServer*,esp_ble_gatts_cb_param_t* p) override {
    portENTER_CRITICAL(&bleDiagMux);bleDiag.disconnected(p?static_cast<uint16_t>(p->disconnect.reason):0);subscription.resetLink();
    keyboardSubscription.resetLink();consumerSubscription.resetLink();
    portEXIT_CRITICAL(&bleDiagMux);
    linked=false;authenticated=false;invalidated=true;pairing=false;connection=0xffff;gattIf=ESP_GATT_IF_NONE;
  }
};
class SecurityEvents : public BLESecurityCallbacks {
  uint32_t onPassKeyRequest() override {
    portENTER_CRITICAL(&bleDiagMux);bleDiag.keyPrompt();portEXIT_CRITICAL(&bleDiagMux);
    // IO_CAP_NONE expects no passkey exchange; this interface requires a
    // numeric return but it must never become a usable authorization.
    authenticated=false;invalidated=true;return 0;
  }
  void onPassKeyNotify(uint32_t) override {
    portENTER_CRITICAL(&bleDiagMux);bleDiag.keyPrompt();portEXIT_CRITICAL(&bleDiagMux);
    authenticated=false;invalidated=true;
  }
  bool onSecurityRequest() override {
    const bool accepted=linked.load()&&!invalidated.load();
    if(!accepted){portENTER_CRITICAL(&bleDiagMux);bleDiag.securityRejected();portEXIT_CRITICAL(&bleDiagMux);}
    return accepted;
  }
  bool onConfirmPIN(uint32_t) override {
    portENTER_CRITICAL(&bleDiagMux);bleDiag.confirmationRejected();portEXIT_CRITICAL(&bleDiagMux);
    authenticated=false;invalidated=true;return false;
  }
  void onAuthenticationComplete(esp_ble_auth_cmpl_t v) override {
    portENTER_CRITICAL(&peerMux);bool same=memcmp(peer,v.bd_addr,6)==0;portEXIT_CRITICAL(&peerMux);
    const bool validLink=linked.load()&&!invalidated.load();
    const bool mode=v.success&&(v.auth_mode&ESP_LE_AUTH_REQ_SC_BOND)==ESP_LE_AUTH_REQ_SC_BOND;
    const auto outcome=!v.success?BenchBleDiag::StackFailure:!same?BenchBleDiag::PeerMismatch:
      !validLink?BenchBleDiag::LinkInvalid:!mode?BenchBleDiag::ModeRejected:BenchBleDiag::Verified;
    authenticated=outcome==BenchBleDiag::Verified;
    if(!authenticated.load())invalidated=true;
    portENTER_CRITICAL(&bleDiagMux);bleDiag.authentication(outcome,v.success?static_cast<uint8_t>(v.auth_mode):0,
      v.success?0:static_cast<uint8_t>(v.fail_reason));portEXIT_CRITICAL(&bleDiagMux);
  }
};
static BLEDescriptor* cccdFor(BLECharacteristic* characteristic){
  return characteristic?characteristic->getDescriptorByUUID(BLEUUID((uint16_t)0x2902)):nullptr;
}
static BLEDescriptor* inputCccd(){return cccdFor(input);}
static void captureInterface(esp_gatts_cb_event_t event,esp_gatt_if_t iface,esp_ble_gatts_cb_param_t* p){
  if(!p)return;
  if(event==ESP_GATTS_CONNECT_EVT&&linked.load()&&!invalidated.load()&&connection.load()==p->connect.conn_id)gattIf=iface;
  if(event==ESP_GATTS_WRITE_EVT&&linked.load()&&!invalidated.load()&&connection.load()==p->write.conn_id&&gattIf.load()==iface){
    auto* ccc=inputCccd();
    if(ccc&&p->write.handle==ccc->getHandle()){
      portENTER_CRITICAL(&bleDiagMux);
      subscription.written(p->write.value,p->write.len,p->write.offset,p->write.is_prep);
      portEXIT_CRITICAL(&bleDiagMux);
    }
    auto* keyboard=cccdFor(keyboardInput);
    if(keyboard&&p->write.handle==keyboard->getHandle()){
      portENTER_CRITICAL(&bleDiagMux);
      keyboardSubscription.written(p->write.value,p->write.len,p->write.offset,p->write.is_prep);
      portEXIT_CRITICAL(&bleDiagMux);
    }
    auto* consumer=cccdFor(consumerInput);
    if(consumer&&p->write.handle==consumer->getHandle()){
      portENTER_CRITICAL(&bleDiagMux);
      consumerSubscription.written(p->write.value,p->write.len,p->write.offset,p->write.is_prep);
      portEXIT_CRITICAL(&bleDiagMux);
    }
  }
}
struct SubscriptionState {BenchSubscription observed;bool valid=false,sdkEnabled=false,iface=false,ready=false;int32_t sdkResult=-1;};
static SubscriptionState subscriptionStateFor(BenchSubscription& channel,BLECharacteristic* characteristic){
  SubscriptionState s;
  portENTER_CRITICAL(&bleDiagMux);s.observed=channel;portEXIT_CRITICAL(&bleDiagMux);
  auto* descriptor=cccdFor(characteristic);uint16_t length=0;const uint8_t* data=nullptr;
  if(descriptor){
    s.sdkResult=esp_ble_gatts_get_attr_value(descriptor->getHandle(),&length,&data);
    s.valid=s.sdkResult==ESP_GATT_OK&&data&&length==2&&data[1]==0&&data[0]<=1;
    s.sdkEnabled=s.valid&&data[0]==1;
  }
  s.iface=gattIf.load()!=ESP_GATT_IF_NONE;
  portENTER_CRITICAL(&bleDiagMux);
  // A write or connection transition during the SDK snapshot invalidates it.
  const bool stable=s.observed.linkGeneration==channel.linkGeneration&&s.observed.writes==channel.writes;
  s.observed=channel;portEXIT_CRITICAL(&bleDiagMux);
  s.ready=stable&&s.observed.ready(permitted(),s.iface,s.sdkEnabled);
  return s;
}
static SubscriptionState subscriptionState(){return subscriptionStateFor(subscription,input);}
#endif
static void bootStage(const char* stage){
  Serial.printf("{\"v\":2,\"diagnostic\":\"boot_stage\",\"stage\":\"%s\",\"certified\":false}\n",stage);
}
void setup(){
  Serial.setTxBufferSize(1024);
  Serial.setTxTimeoutMs(100);
  pinMode(0,INPUT_PULLUP);Serial.begin(115200);bootStage("serial_ready");
  snprintf(board,sizeof board,"%012llx",(unsigned long long)(ESP.getEfuseMac()&0xffffffffffffULL));boot=nonce();
  BLEDevice::init(BENCH_BLE_NAME);
  if(esp_bt_controller_get_status()!=ESP_BT_CONTROLLER_STATUS_ENABLED||esp_bluedroid_get_status()!=ESP_BLUEDROID_STATUS_ENABLED){bootStage("ble_unavailable");return;}
  bootStage("ble_initialized");
#ifndef PHONEFLOW_FLEET
  BLEDevice::setEncryptionLevel(ESP_BLE_SEC_ENCRYPT);
#endif
  static SecurityEvents securityEvents;BLEDevice::setSecurityCallbacks(&securityEvents);
  static BLESecurity security;security.setAuthenticationMode(ESP_LE_AUTH_REQ_SC_BOND);
  security.setCapability(ESP_IO_CAP_NONE);security.setKeySize(16);
  security.setInitEncryptionKey(ESP_BLE_ENC_KEY_MASK|ESP_BLE_ID_KEY_MASK);
  security.setRespEncryptionKey(ESP_BLE_ENC_KEY_MASK|ESP_BLE_ID_KEY_MASK);
  BLEDevice::setCustomGattsHandler(captureInterface);server=BLEDevice::createServer();static ServerEvents serverEvents;if(!server){bootStage("server_unavailable");return;}
  server->setCallbacks(&serverEvents);bootStage("server_created");
  static BLEHIDDevice hid(server);input=hid.inputReport(1);
  if(!input){bootStage("input_unavailable");return;}
  keyboardInput=hid.inputReport(2);
  if(!keyboardInput||keyboardInput==input){bootStage("keyboard_unavailable");return;}
  consumerInput=hid.inputReport(3);
  if(!consumerInput||consumerInput==keyboardInput||consumerInput==input){bootStage("consumer_unavailable");return;}
  bootStage("hid_created");
  // Manufacturer characteristic is optional. SDK manufacturer(name) assumes
  // manufacturer() was called first; omit it rather than dereference an absent characteristic.
  memcpy(mapBytes,COMPOSITE_MAP,sizeof mapBytes);
  uint8_t mouseZero[4]={},keyboardZero[8]={};
  input->setValue(mouseZero,sizeof mouseZero);keyboardInput->setValue(keyboardZero,sizeof keyboardZero);
  consumerInput->setValue(mouseZero,2);
  hid.hidInfo(0,0);hid.reportMap(mapBytes,sizeof mapBytes);hid.startServices();
  bootStage("service_start_returned");
  auto* advertising=BLEDevice::getAdvertising();
  if(!advertising){bootStage("advertising_unavailable");return;}
  configurePointerAdvertising();
#ifdef PHONEFLOW_FLEET
  if(!fleetTasks()){bootStage("worker_unavailable");return;}
#endif
  enableLoopWDT();watchdogReady=esp_task_wdt_status(nullptr)==ESP_OK;
  bootReady=watchdogReady;bootStage(bootReady?"ready":"watchdog_unavailable");
  // No advertising, pairing or input on startup.
}
