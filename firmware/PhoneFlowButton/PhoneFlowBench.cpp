// Separate bench-only build: ordinary BLE keyboard capability probe. Does not
// accept arbitrary keycodes, target applications, text, coordinates or scripts.
// Only a manually paired, encrypted, single connection and local physical
// confirmation permit one fixed F8 event on an isolated test page.
#ifdef PHONEFLOW_HID_BENCH
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEHIDDevice.h>
#include <BLESecurity.h>
#include <esp_random.h>
#include <esp_task_wdt.h>
#include <esp_bt.h>
#include <esp_bt_main.h>
#include <atomic>
#include "BenchGate.h"
#include "BenchWire.h"
#include "BenchButton.h"
#include "BenchAttempt.h"
#include "BenchBleDiag.h"
#include "BenchAdvDiag.h"

static BLEServer* server=nullptr;
static BLECharacteristic* input=nullptr;
static std::atomic<uint16_t> connection{0xffff},gattIf{ESP_GATT_IF_NONE};
static std::atomic<bool> linked{false},authenticated{false},pairing{false},invalidated{false};
static portMUX_TYPE peerMux=portMUX_INITIALIZER_UNLOCKED;
static portMUX_TYPE bleDiagMux=portMUX_INITIALIZER_UNLOCKED;
static BenchBleDiag bleDiag;
static BenchHidDiag hidDiag;
static BenchSubscription subscription;
static BenchAdvDiag advDiag;
static uint8_t peer[6]={};
static BenchGate gate;
static uint32_t boot=0,command=0,releaseAt=0;
static std::atomic<uint32_t> pairUntil{0};
static bool watchdogReady=false;
static bool bootReady=false;
static bool reportDown=false,cancelPress=false,deferredReply=false;
static BenchButton button;
static BenchAttempt attempt;
static uint32_t lastObservedSession=0;
static portMUX_TYPE edgeMux=portMUX_INITIALIZER_UNLOCKED;
static volatile uint32_t irqEdges=0,irqLastMicros=0;
static uint32_t infoQueries=0,diagQueries=0;
static const char* buttonReason="await_release";
static void IRAM_ATTR observeEdge(){
  portENTER_CRITICAL_ISR(&edgeMux);++irqEdges;irqLastMicros=micros();portEXIT_CRITICAL_ISR(&edgeMux);
}
static bool quietEdges(){
  portENTER_CRITICAL(&edgeMux);bool quiet=(uint32_t)(micros()-irqLastMicros)>=40000;portEXIT_CRITICAL(&edgeMux);return quiet;
}
static uint32_t edgeCount(){
  portENTER_CRITICAL(&edgeMux);uint32_t result=irqEdges;portEXIT_CRITICAL(&edgeMux);return result;
}
static char board[13]={},line[160]={};
static size_t used=0;
static bool overflow=false;

#ifdef PHONEFLOW_POINTER_BENCH
#include "BenchPointer.h"
#define BENCH_FIRMWARE "phoneflow-pointer-bench"
#define BENCH_BLE_NAME "PhoneFlow Bench Pointer"
#define BENCH_APPEARANCE HID_MOUSE
static uint8_t mapBytes[sizeof POINTER_MAP];
#else
#define BENCH_FIRMWARE "phoneflow-hid-bench"
#define BENCH_BLE_NAME "PhoneFlow Bench Keyboard"
#define BENCH_APPEARANCE HID_KEYBOARD
// Standard report-mode keyboard, fixed key usage in this bench only.
static uint8_t mapBytes[]={
  0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
  0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x08,0x81,0x02,
  0x95,0x01,0x75,0x08,0x81,0x01,
  0x95,0x06,0x75,0x08,0x15,0x00,0x25,0x73,0x05,0x07,0x19,0x00,0x29,0x73,0x81,0x00,0xc0
};
#endif
#ifdef PHONEFLOW_POINTER_BENCH
// Standard discoverable legacy advertisement and separate full scan-response name.
// Keep each under the 31-byte limit; SDK wrapper's default mixes long name, TX,
// Appearance, Flags and UUID in one payload and does not expose result codes.
static uint8_t benchAdvData[]={2,0x01,0x06,3,0x03,0x12,0x18,3,0x19,0xc2,0x03};
static uint8_t benchScanData[sizeof(BENCH_BLE_NAME)+1]={};
static esp_ble_adv_params_t benchAdvParams={};
static_assert(sizeof(benchAdvData)<=31&&sizeof(benchScanData)<=31,"legacy advertising capacity");
static_assert(BENCH_APPEARANCE==0x03c2,"standard HID mouse appearance");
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
#endif
static uint32_t nonce(){uint32_t x=esp_random();return x?x:1;}
static const char* stateName(){
  if(!bootReady)return "unavailable";
  switch(gate.state()){
    case BenchGate::Armed:return "armed";case BenchGate::Prepared:return "prepared";
    case BenchGate::Dispatched:return "dispatched";case BenchGate::Unknown:return "unknown";
    case BenchGate::Rejected:return "rejected";default:return "idle";
  }
}
static bool permitted(){return bootReady&&watchdogReady&&linked.load()&&authenticated.load()&&!invalidated.load()&&server->getConnectedCount()==1;}
class ServerEvents : public BLEServerCallbacks {
  void onConnect(BLEServer* s,esp_ble_gatts_cb_param_t* p) override {
    const bool window=pairing.exchange(false)&&(int32_t)(millis()-pairUntil.load())<0;
    portENTER_CRITICAL(&bleDiagMux);advDiag.connected();portEXIT_CRITICAL(&bleDiagMux);
    if(!window||linked.exchange(true)){
      portENTER_CRITICAL(&bleDiagMux);bleDiag.connected(window?BenchBleDiag::Busy:BenchBleDiag::WindowClosed);portEXIT_CRITICAL(&bleDiagMux);
      invalidated=true;authenticated=false;s->disconnect(p->connect.conn_id);return;
    }
    portENTER_CRITICAL(&bleDiagMux);bleDiag.connected(BenchBleDiag::Accepted);subscription.resetLink();portEXIT_CRITICAL(&bleDiagMux);
    authenticated=false; invalidated=false;connection=p->connect.conn_id;
    portENTER_CRITICAL(&peerMux);memcpy(peer,p->connect.remote_bda,6);portEXIT_CRITICAL(&peerMux);
    const auto result=esp_ble_set_encryption(p->connect.remote_bda,ESP_BLE_SEC_ENCRYPT);
    portENTER_CRITICAL(&bleDiagMux);bleDiag.encryption(result);portEXIT_CRITICAL(&bleDiagMux);
  }
  void onDisconnect(BLEServer*,esp_ble_gatts_cb_param_t* p) override {
    portENTER_CRITICAL(&bleDiagMux);bleDiag.disconnected(p?static_cast<uint16_t>(p->disconnect.reason):0);subscription.resetLink();portEXIT_CRITICAL(&bleDiagMux);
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
static BLEDescriptor* inputCccd(){
  return input?input->getDescriptorByUUID(BLEUUID((uint16_t)0x2902)):nullptr;
}
static void captureInterface(esp_gatts_cb_event_t event,esp_gatt_if_t iface,esp_ble_gatts_cb_param_t* p){
  if(!p)return;
  if(event==ESP_GATTS_CONNECT_EVT&&linked.load()&&!invalidated.load()&&connection.load()==p->connect.conn_id)gattIf=iface;
#ifdef PHONEFLOW_POINTER_BENCH
  if(event==ESP_GATTS_WRITE_EVT&&linked.load()&&!invalidated.load()&&connection.load()==p->write.conn_id&&gattIf.load()==iface){
    auto* ccc=inputCccd();
    if(ccc&&p->write.handle==ccc->getHandle()){
      portENTER_CRITICAL(&bleDiagMux);
      subscription.written(p->write.value,p->write.len,p->write.offset,p->write.is_prep);
      portEXIT_CRITICAL(&bleDiagMux);
    }
  }
#endif
}
struct SubscriptionState {BenchSubscription observed;bool valid=false,sdkEnabled=false,iface=false,ready=false;int32_t sdkResult=-1;};
static SubscriptionState subscriptionState(){
  SubscriptionState s;
  portENTER_CRITICAL(&bleDiagMux);s.observed=subscription;portEXIT_CRITICAL(&bleDiagMux);
  auto* descriptor=inputCccd();uint16_t length=0;const uint8_t* data=nullptr;
  if(descriptor){
    s.sdkResult=esp_ble_gatts_get_attr_value(descriptor->getHandle(),&length,&data);
    s.valid=s.sdkResult==ESP_GATT_OK&&data&&length==2&&data[1]==0&&data[0]<=1;
    s.sdkEnabled=s.valid&&data[0]==1;
  }
  s.iface=gattIf.load()!=ESP_GATT_IF_NONE;
  portENTER_CRITICAL(&bleDiagMux);
  // A write or connection transition during the SDK snapshot invalidates it.
  const bool stable=s.observed.linkGeneration==subscription.linkGeneration&&s.observed.writes==subscription.writes;
  s.observed=subscription;portEXIT_CRITICAL(&bleDiagMux);
  s.ready=stable&&s.observed.ready(permitted(),s.iface,s.sdkEnabled);
  return s;
}
static bool inputSubscribed(){
#ifdef PHONEFLOW_POINTER_BENCH
  return subscriptionState().ready;
#else
  return true; // retain independently validated keyboard behavior
#endif
}
static bool reportStage(bool action,BenchHidDiag::Stage stage,bool iface=false,bool notify=false,int32_t result=0){
  portENTER_CRITICAL(&bleDiagMux);hidDiag.record(action,stage,iface,notify,result);portEXIT_CRITICAL(&bleDiagMux);
  return stage==BenchHidDiag::SdkAccepted;
}
#ifdef PHONEFLOW_POINTER_BENCH
static bool report(uint8_t (&data)[3]){
  const bool action=data[0]||data[1]||data[2];
  if(!input)return reportStage(action,BenchHidDiag::MissingCharacteristic);
  if(!pointerFixedReport(data))return reportStage(action,BenchHidDiag::InvalidFixed);
  const uint16_t conn=connection.load();
  auto* ccc=static_cast<BLE2902*>(input->getDescriptorByUUID(BLEUUID((uint16_t)0x2902)));
  const auto iface=gattIf.load();
  const bool ifaceKnown=iface!=ESP_GATT_IF_NONE;
  if(!permitted())return reportStage(action,BenchHidDiag::PolicyBlocked,ifaceKnown);
  if(conn==0xffff)return reportStage(action,BenchHidDiag::ConnectionMissing,ifaceKnown);
  if(!ccc||!inputSubscribed())return reportStage(action,BenchHidDiag::SubscriptionMissing,ifaceKnown);
  if(!ifaceKnown)return reportStage(action,BenchHidDiag::InterfaceMissing,false,true);
  // Send at most one non-neutral relative report. Characteristic value
  // remains neutral, so a later read cannot replay relative movement.
  const auto rc=esp_ble_gatts_send_indicate((esp_gatt_if_t)iface,conn,input->getHandle(),sizeof data,data,false);
  return reportStage(action,rc==ESP_OK?BenchHidDiag::SdkAccepted:BenchHidDiag::SdkRejected,true,true,rc);
}
static void neutral(){
  // Relative motion is stateless; zero is an optional neutral notification.
  uint8_t zero[3]={};report(zero);
  reportDown=false;gate.finish();
}
#else
static bool report(uint8_t (&data)[8]){
  const bool action=data[2]!=0;
  if(!input)return reportStage(action,BenchHidDiag::MissingCharacteristic);
  if(!action)input->setValue(data,sizeof data);
  const uint16_t conn=connection.load();
  auto* ccc=static_cast<BLE2902*>(input->getDescriptorByUUID(BLEUUID((uint16_t)0x2902)));
  if(!permitted())return reportStage(action,BenchHidDiag::PolicyBlocked);
  if(conn==0xffff)return reportStage(action,BenchHidDiag::ConnectionMissing);
  if(!ccc||!ccc->getNotifications())return reportStage(action,BenchHidDiag::SubscriptionMissing);
  const auto iface=gattIf.load();
  if(iface==ESP_GATT_IF_NONE)return reportStage(action,BenchHidDiag::InterfaceMissing,false,true);
  if(action)input->setValue(data,sizeof data);
  const auto rc=esp_ble_gatts_send_indicate((esp_gatt_if_t)iface,conn,input->getHandle(),sizeof data,data,false);
  return reportStage(action,rc==ESP_OK?BenchHidDiag::SdkAccepted:BenchHidDiag::SdkRejected,true,true,rc);
}
static void neutral(){
  uint8_t zero[8]={};report(zero);
  reportDown=false;gate.finish(); // NOT a phone delivery or release confirmation.
}
#endif
static void cancel(){if(reportDown)neutral();gate.cancel();}
static void info(uint32_t query){
  ++infoQueries;
  Serial.printf("{\"v\":2,\"firmware\":\"" BENCH_FIRMWARE "\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"session\":\"%08lx\",\"generation\":1,\"paired\":%s,\"state\":\"%s\",\"certified\":false}\n",
    (unsigned long)query,board,(unsigned long)boot,(unsigned long)gate.session(),permitted()?"true":"false",stateName());
}
static const char* attemptMode(){return attempt.mode()==BenchAttempt::Observe?"observe":attempt.mode()==BenchAttempt::Execute?"execute":"none";}
static const char* attemptState(){switch(attempt.state()){case BenchAttempt::Waiting:return "waiting";case BenchAttempt::Complete:return "complete";case BenchAttempt::Expired:return "expired";default:return "idle";}}
static void diag(uint32_t query){
  ++diagQueries;
  Serial.printf("{\"v\":2,\"diagnostic\":\"button\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"session\":\"%08lx\",\"generation\":1,\"paired\":%s,\"state\":\"%s\",\"uptime\":%lu,\"edges\":%lu,\"raw_press\":%lu,\"raw_release\":%lu,\"stable_press\":%lu,\"stable_release\":%lu,\"raw_ms\":%lu,\"stable_ms\":%lu,\"info_q\":%lu,\"diag_q\":%lu,\"reason\":\"%s\",\"attempt\":\"%08lx\",\"attempt_mode\":\"%s\",\"attempt_state\":\"%s\",\"certified\":false}\n",
    (unsigned long)query,board,(unsigned long)boot,(unsigned long)gate.session(),permitted()?"true":"false",stateName(),
    (unsigned long)millis(),(unsigned long)edgeCount(),(unsigned long)button.rawPress,(unsigned long)button.rawRelease,(unsigned long)button.stablePress,(unsigned long)button.stableRelease,
    (unsigned long)button.rawChanged,(unsigned long)button.stableChanged,(unsigned long)infoQueries,(unsigned long)diagQueries,buttonReason,(unsigned long)attempt.token(),attemptMode(),attemptState());
}
static void bleDiagnostic(uint32_t query){
  BenchBleDiag value;
  portENTER_CRITICAL(&bleDiagMux);value=bleDiag;portEXIT_CRITICAL(&bleDiagMux);
  Serial.printf("{\"v\":2,\"diagnostic\":\"ble\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"generation\":1,\"certified\":false,"
    "\"windows\":%lu,\"connects\":%lu,\"rejects\":%lu,\"connect_reason\":%u,\"enc_requests\":%lu,\"enc_result\":%ld,"
    "\"auth_events\":%lu,\"auth_ok\":%lu,\"auth_fail\":%lu,\"auth_mode\":%u,\"auth_error\":%u,\"auth_outcome\":%u,"
    "\"disconnects\":%lu,\"disconnect_reason\":%u,\"security_rejects\":%lu,\"key_prompts\":%lu,\"confirm_rejects\":%lu}\n",
    (unsigned long)query,board,(unsigned long)boot,(unsigned long)value.windows,(unsigned long)value.connects,
    (unsigned long)value.rejects,(unsigned)value.connectReason,(unsigned long)value.encRequests,(long)value.encResult,
    (unsigned long)value.authEvents,(unsigned long)value.authOk,(unsigned long)value.authFail,(unsigned)value.authMode,
    (unsigned)value.authError,(unsigned)value.authOutcome,(unsigned long)value.disconnects,(unsigned)value.disconnectReason,
    (unsigned long)value.securityRejects,(unsigned long)value.keyPrompts,(unsigned long)value.confirmRejects);
}
static void advDiagnostic(uint32_t query){
  BenchAdvDiag v;portENTER_CRITICAL(&bleDiagMux);v=advDiag;portEXIT_CRITICAL(&bleDiagMux);
  Serial.printf("{\"v\":2,\"diagnostic\":\"adv\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"generation\":1,\"certified\":false,"
    "\"adv_rc\":%ld,\"rsp_rc\":%ld,\"adv_status\":%ld,\"rsp_status\":%ld,\"start_rc\":%ld,\"start_status\":%ld,\"stop_rc\":%ld,\"stop_status\":%ld,"
    "\"starts\":%lu,\"stops\":%lu,\"start_pending\":%s,\"stop_pending\":%s,\"active\":%s}\n",
    (unsigned long)query,board,(unsigned long)boot,(long)v.advRc,(long)v.rspRc,(long)v.advStatus,(long)v.rspStatus,
    (long)v.startRc,(long)v.startStatus,(long)v.stopRc,(long)v.stopStatus,(unsigned long)v.starts,(unsigned long)v.stops,
    v.startPending?"true":"false",v.stopPending?"true":"false",v.active?"true":"false");
}
static void hidDiagnostic(uint32_t query){
  BenchHidDiag value;
  portENTER_CRITICAL(&bleDiagMux);value=hidDiag;portEXIT_CRITICAL(&bleDiagMux);
  Serial.printf("{\"v\":2,\"diagnostic\":\"hid\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"generation\":1,\"certified\":false,"
    "\"actions\":%lu,\"neutrals\":%lu,\"sdk_calls\":%lu,\"sdk_accepted\":%lu,\"stage\":%u,\"sdk_result\":%ld,"
    "\"interface_known\":%s,\"notify_enabled\":%s}\n",
    (unsigned long)query,board,(unsigned long)boot,(unsigned long)value.actions,(unsigned long)value.neutrals,
    (unsigned long)value.sdkCalls,(unsigned long)value.sdkAccepted,(unsigned)value.stage,(long)value.sdkResult,
    value.interfaceKnown?"true":"false",value.notifyEnabled?"true":"false");
}
static void subscriptionDiagnostic(uint32_t query){
  auto s=subscriptionState();
  Serial.printf("{\"v\":2,\"diagnostic\":\"subscription\",\"query\":\"%08lx\",\"board\":\"%s\",\"boot\":\"%08lx\",\"generation\":1,\"certified\":false,"
    "\"writes\":%lu,\"enables\":%lu,\"disables\":%lu,\"invalid\":%lu,\"link_generation\":%lu,\"callback_enabled\":%s,\"sdk_valid\":%s,\"sdk_enabled\":%s,\"interface_known\":%s,\"ready\":%s,\"sdk_result\":%ld}\n",
    (unsigned long)query,board,(unsigned long)boot,(unsigned long)s.observed.writes,(unsigned long)s.observed.enables,
    (unsigned long)s.observed.disables,(unsigned long)s.observed.invalid,(unsigned long)s.observed.linkGeneration,
    s.observed.callbackEnabled?"true":"false",s.valid?"true":"false",s.sdkEnabled?"true":"false",s.iface?"true":"false",s.ready?"true":"false",(long)s.sdkResult);
}
static void reply(bool ok){
  Serial.printf("{\"v\":2,\"board\":\"%s\",\"boot\":\"%08lx\",\"session\":\"%08lx\",\"generation\":1,\"state\":\"%s\",\"command\":\"%08lx\",\"certified\":false}\n",board,(unsigned long)boot,(unsigned long)gate.session(),ok?stateName():"rejected",(unsigned long)(ok?command:0));
}
static void process(){
  line[used]=0;if(overflow){Serial.println("{\"v\":2,\"state\":\"rejected\"}");return;}
  BenchRequest r=benchParse(line,board,boot,gate.session());if(r.kind==BenchRequest::Info){info(r.query);return;}
  if(r.kind==BenchRequest::Diag){diag(r.query);return;}
  if(r.kind==BenchRequest::BleDiag){bleDiagnostic(r.query);return;}
  if(r.kind==BenchRequest::HidDiag){hidDiagnostic(r.query);return;}
  if(r.kind==BenchRequest::AdvDiag){advDiagnostic(r.query);return;}
  if(r.kind==BenchRequest::SubscriptionDiag){subscriptionDiagnostic(r.query);return;}
  uint32_t now=millis();bool ok=false;
  if(r.kind==BenchRequest::BeginObserve||r.kind==BenchRequest::BeginExecute){
    bool observe=r.kind==BenchRequest::BeginObserve;
    bool released=button.ready&&!button.rawDown&&!button.stableDown&&now-button.rawChanged>=40&&quietEdges()&&digitalRead(0)==HIGH;
    bool quiet=gate.state()==BenchGate::Idle||gate.state()==BenchGate::Rejected;
    bool prior=observe||(lastObservedSession&&gate.session()==lastObservedSession&&gate.state()==BenchGate::Rejected);
    if(permitted()&&inputSubscribed()&&quiet&&prior&&attempt.begin(now,r.query,observe?BenchAttempt::Observe:BenchAttempt::Execute,released)){
      buttonReason="attempt_ready";
    }else buttonReason=permitted()&&!inputSubscribed()?"subscription_missing":"attempt_refused";
    diag(r.query);return;
  }
  if(r.kind==BenchRequest::Prepare&&permitted()&&inputSubscribed()&&attempt.canExecute()){
    ok=gate.prepare(now,r.session,r.command,r.window);if(ok)command=r.command;
  }else if(r.kind==BenchRequest::Execute&&permitted()&&inputSubscribed()&&attempt.canExecute()&&gate.execute(now,r.session,r.command)){
#ifdef PHONEFLOW_POINTER_BENCH
    uint8_t data[3]={POINTER_MOVE[0],POINTER_MOVE[1],POINTER_MOVE[2]};
#else
    uint8_t data[8]={0,0,0x41}; // fixed F8 only.
#endif
    reportDown=true;releaseAt=millis()+35;ok=true;
    if(!report(data))neutral();
  }else if(r.kind==BenchRequest::Cancel&&r.command==command){cancel();ok=true;}
  else if(r.kind==BenchRequest::Status&&r.command==command){ok=true;}
  if(reportDown){deferredReply=true;return;}
  reply(ok);
}
static void bootStage(const char* stage){
  Serial.printf("{\"v\":2,\"diagnostic\":\"boot_stage\",\"stage\":\"%s\",\"certified\":false}\n",stage);
}
void setup(){
  pinMode(0,INPUT_PULLUP);attachInterrupt(digitalPinToInterrupt(0),observeEdge,CHANGE);Serial.begin(115200);bootStage("serial_ready");
  snprintf(board,sizeof board,"%012llx",(unsigned long long)(ESP.getEfuseMac()&0xffffffffffffULL));boot=nonce();
  BLEDevice::init(BENCH_BLE_NAME);
  if(esp_bt_controller_get_status()!=ESP_BT_CONTROLLER_STATUS_ENABLED||esp_bluedroid_get_status()!=ESP_BLUEDROID_STATUS_ENABLED){bootStage("ble_unavailable");return;}
  bootStage("ble_initialized");
  BLEDevice::setEncryptionLevel(ESP_BLE_SEC_ENCRYPT);
  static SecurityEvents securityEvents;BLEDevice::setSecurityCallbacks(&securityEvents);
  static BLESecurity security;security.setAuthenticationMode(ESP_LE_AUTH_REQ_SC_BOND);
  security.setCapability(ESP_IO_CAP_NONE);security.setKeySize(16);
  security.setInitEncryptionKey(ESP_BLE_ENC_KEY_MASK|ESP_BLE_ID_KEY_MASK);
  security.setRespEncryptionKey(ESP_BLE_ENC_KEY_MASK|ESP_BLE_ID_KEY_MASK);
  BLEDevice::setCustomGattsHandler(captureInterface);server=BLEDevice::createServer();static ServerEvents serverEvents;if(!server){bootStage("server_unavailable");return;}
  server->setCallbacks(&serverEvents);bootStage("server_created");
  static BLEHIDDevice hid(server);input=hid.inputReport(1);
  if(!input){bootStage("input_unavailable");return;}
  bootStage("hid_created");
  // Manufacturer characteristic is optional. SDK manufacturer(name) assumes
  // manufacturer() was called first; omit it rather than dereference an absent characteristic.
#ifdef PHONEFLOW_POINTER_BENCH
  memcpy(mapBytes,POINTER_MAP,sizeof mapBytes);
  uint8_t neutralValue[3]={};input->setValue(neutralValue,sizeof neutralValue);
#endif
  hid.hidInfo(0,0);hid.reportMap(mapBytes,sizeof mapBytes);hid.startServices();
  bootStage("service_start_returned");
  auto* advertising=BLEDevice::getAdvertising();
  if(!advertising){bootStage("advertising_unavailable");return;}
#ifdef PHONEFLOW_POINTER_BENCH
  configurePointerAdvertising();
#else
  advertising->setAppearance(BENCH_APPEARANCE);
  advertising->addServiceUUID(hid.hidService()->getUUID());
#endif
  enableLoopWDT();watchdogReady=esp_task_wdt_status(nullptr)==ESP_OK;
  bootReady=watchdogReady;bootStage(bootReady?"ready":"watchdog_unavailable");
  // No advertising, pairing or input on startup. Physical BOOT key release opens a finite window.
}
void loop(){
  uint32_t now=millis();gate.tick(now);attempt.tick(now);if(!permitted())attempt.invalidate();
  if(reportDown&&((int32_t)(now-releaseAt)>=0||!permitted()))neutral();
  if(deferredReply&&!reportDown){deferredReply=false;reply(true);}
  if(invalidated.load()&&gate.state()!=BenchGate::Idle&&gate.state()!=BenchGate::Unknown&&gate.state()!=BenchGate::Rejected)cancel();
#ifdef PHONEFLOW_POINTER_BENCH
  if(pairing.load()&&(int32_t)(now-pairUntil.load())>=0){pairing=false;stopPointerAdvertising();}
  // A delayed successful start after expiry may not reopen the physical window.
  if(!pairing.load()&&!linked.load())stopPointerAdvertising();
#else
  if(pairing.load()&&(int32_t)(now-pairUntil.load())>=0){pairing=false;BLEDevice::stopAdvertising();}
#endif
  // Only the existing 40ms stable polled press/release can authorize.
  // ISR counts raw physical edges for diagnosis; it cannot change the gate.
  BenchButton::Event event=button.sample(now,digitalRead(0)==LOW);
  if(event==BenchButton::Ready){buttonReason="ready";}
  else if(event==BenchButton::Press){
    buttonReason="stable_press";
    cancelPress=gate.state()==BenchGate::Armed||gate.state()==BenchGate::Prepared||gate.state()==BenchGate::Dispatched;
    if(cancelPress){cancel();buttonReason="cancelled";}
    else if(permitted()){attempt.press(now);}
  }else if(event==BenchButton::Release){
    if(cancelPress){cancelPress=false;buttonReason="cancelled";}
    else if(bootReady&&watchdogReady&&!linked.load()&&!pairing.load()&&server->getConnectedCount()==0
#ifdef PHONEFLOW_POINTER_BENCH
      &&pointerAdvReady()
#endif
      ){
      gate=BenchGate();attempt.invalidate();lastObservedSession=0;command=0;invalidated=false;pairUntil=now+30000;pairing=true;
      portENTER_CRITICAL(&bleDiagMux);bleDiag.opened();portEXIT_CRITICAL(&bleDiagMux);
#ifdef PHONEFLOW_POINTER_BENCH
      startPointerAdvertising();
#else
      BLEDevice::startAdvertising();
#endif
      buttonReason="pair_window";
    }else if(permitted()&&!reportDown&&gate.state()!=BenchGate::Unknown&&attempt.release(now)){
      gate.arm(now,nonce());command=0;buttonReason="armed";
      if(attempt.mode()==BenchAttempt::Observe)lastObservedSession=gate.session();
    }else if(gate.state()==BenchGate::Unknown){buttonReason="unknown_blocked";}
    else if(!bootReady||!watchdogReady){buttonReason="not_ready";}
    else if(!linked.load()||!authenticated.load()||invalidated.load()){buttonReason="link_blocked";}
    else{buttonReason="gate_blocked";}
  }
  for(int i=0;!reportDown&&i<64&&Serial.available();++i){char ch=(char)Serial.read();
    if(ch=='\n'){process();used=0;overflow=false;}
    else if(ch=='\r'||ch<32||ch>126){overflow=true;}
    else if(used<sizeof line-1)line[used++]=ch;else overflow=true;
  }
  delay(2);
}
#endif
