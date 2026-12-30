#ifdef PHONEFLOW_FLEET
#include "FleetMain.h"
#else
#include "Radio.h"
#include "Navigation.h"
#include "Gestures.h"

static Nav::Lease lease;
static Nav::Receipt previous;
static Nav::ResumeGate gate;
static Nav::ResumeGate restore;
static uint32_t restoredLink=0;
static uint32_t issuedLink=0, mouseWrites=0, keyWrites=0;
static bool stopping=false;
static bool afterTap=false;
static uint32_t aimedWindow=0,aimedSeq=0,aimedAt=0;
static int aimedX=0,aimedY=0,aimedEdge=0,aimedStep=0;

static bool sameLink(const SubscriptionState& m,const SubscriptionState& k) {
  return bootReady && permitted() && m.iface && k.iface &&
    m.observed.linkGeneration && m.observed.linkGeneration==k.observed.linkGeneration &&
    !m.observed.invalid && !k.observed.invalid;
}

// Android can restore an enrolled composite HID without a fresh CCCD write.
// Keep that evidence separate. Never set the CCCD, invent a write, or ignore
// a partial subscription, disable or malformed descriptor from this link.
static bool restorable(const SubscriptionState& m,const SubscriptionState& k) {
  return sameLink(m,k) && reconnecting.load() && m.valid && k.valid &&
         !m.observed.touched && !k.observed.touched;
}

static bool restored(const SubscriptionState& m,const SubscriptionState& k) {
  return restoredLink && restoredLink==m.observed.linkGeneration && restorable(m,k);
}

static bool both(const SubscriptionState& m,const SubscriptionState& k) {
  return (sameLink(m,k) && m.ready && k.ready) || restored(m,k);
}

static bool stillBound() {
  auto m=subscriptionState(), k=subscriptionStateFor(keyboardSubscription,keyboardInput);
  return both(m,k) && m.observed.linkGeneration==issuedLink &&
    m.observed.writes==mouseWrites && k.observed.writes==keyWrites;
}

static int consumerMode() {
  auto c=subscriptionStateFor(consumerSubscription,consumerInput);
  if(!c.iface||!c.valid||!permitted()||c.observed.invalid||c.observed.linkGeneration!=issuedLink)return 0;
  if(c.ready)return 1;
  return restoredLink && restoredLink==issuedLink && !c.observed.touched?2:0;
}

static bool idle() {
  return bootReady && button.ready && digitalRead(0)==HIGH && !button.stableDown &&
    !lease.window && !pairing.load() && !linked.load() && pointerAdvReady() &&
    !server->getConnectedCount();
}

static void openLink(bool resume,const char* tag=nullptr) {
  if (!idle() || gate.held || (resume && !selectBond(tag))) return;
  afterTap=false;
  aimedWindow=0;
  gate.stop();
  restoredLink=0;
  restore.stop();
  auto now=millis();
  lease.begin(now,nonce());
  reconnecting=resume;
  invalidated=false;
  pairUntil=now+(resume?20000:90000);
  pairing=true;
  startPointerAdvertising();
  if (!pairing.load() && !linked.load()) lease.stop();
}

static void status(unsigned long query) {
  auto m=subscriptionState(), k=subscriptionStateFor(keyboardSubscription,keyboardInput);
  issuedLink=m.observed.linkGeneration;
  mouseWrites=m.observed.writes; keyWrites=k.observed.writes;
  auto now=millis();
  lease.issue(now,nonce(),both(m,k) && digitalRead(0)==HIGH,afterTap);
  int bonds=bootReady?esp_ble_get_bond_device_num():0;
  gate.issue(now,nonce(),bonds>=1 && bonds<=8 && idle());
  restore.issue(now,nonce(),lease.active(now) && !gate.held && !restoredLink &&
                bonds>=1 && bonds<=8 && restorable(m,k) && digitalRead(0)==HIGH);
  portENTER_CRITICAL(&bleDiagMux);
  auto diag=bleDiag;
  portEXIT_CRITICAL(&bleDiagMux);
  Serial.printf(R"({"v":3,"ext":1,"corners":1,"rapid":1,"guided":1,"type":"nav","query":%lu,"board":"%s","boot":%lu,"window":%lu,"ttl":%lu,"link":%lu,"paired":%d,"adv":%d,"mouse":%d,"keys":%d,"mw":%lu,"kw":%lu,"count":%lu,"ticket":%lu,"aim":%lu,"resume":%lu,"held":%d,"bonds":%d,"conn":%u,"auth":%u,"mode":%u,"err":%u,"dc":%u,"restore":%lu,"cached":%d,"consumer":%d})" "\n",
      query,board,(unsigned long)boot,(unsigned long)lease.window,
      (unsigned long)(lease.active(now)?Nav::Lease::lifetime-(now-lease.last):0),
      (unsigned long)issuedLink,permitted(),pairing.load(),m.ready,k.ready,
      (unsigned long)mouseWrites,(unsigned long)keyWrites,
      (unsigned long)lease.count,(unsigned long)lease.token,(unsigned long)lease.aimToken,(unsigned long)gate.token,
      gate.held,bonds,diag.connectReason,diag.authOutcome,diag.authMode,diag.authError,diag.disconnectReason,
      (unsigned long)restore.token,restored(m,k),consumerMode());
#ifdef ESP_PLATFORM
  // An additional short transfer releases exact 64-byte HWCDC frames.
  Serial.write('\n');
#endif
}

static void closeLink() {
  afterTap=false;
  aimedWindow=0;
  gate.stop();
  restore.stop();
  restoredLink=0;
  lease.stop(); invalidated=true;
  if (pairing.exchange(false)) stopPointerAdvertising();
  auto conn=connection.load();
  if (linked.load() && conn!=0xffff) server->disconnect(conn);
}

static bool submit(const Nav::Report& motion) {
  if (!stillBound() || digitalRead(0)==LOW) return false;
  auto* channel=motion.keyboard?keyboardInput:input;
  const uint16_t size=motion.keyboard?8:4;
  const auto conn=connection.load(), iface=gattIf.load();
  if(conn==0xffff || iface==ESP_GATT_IF_NONE || !channel) return false;
  uint8_t value[8]={}, clear[8]={};
  memcpy(value,motion.bytes,size);
  auto sent=esp_ble_gatts_send_indicate(iface,conn,channel->getHandle(),size,value,false);
  delay(38);
  // On a possible partial send clear that same channel once. Never repeat a press.
  if (!permitted() || connection.load()!=conn || gattIf.load()!=iface ||
      subscriptionState().observed.linkGeneration!=issuedLink) return false;
  auto released=esp_ble_gatts_send_indicate(iface,conn,channel->getHandle(),size,clear,false);
  return sent==ESP_OK && released==ESP_OK && stillBound();
}

struct RadioDriver {
  uint16_t conn=connection.load(),iface=gattIf.load();
  bool active() const {
    return digitalRead(0)==HIGH && !(Serial.available() && Serial.peek()=='!') &&
      permitted() && connection.load()==conn && gattIf.load()==iface;
  }
  bool wait(int ms) {
#ifdef ESP_PLATFORM
    // The bounded fine move can outlast the loop watchdog. Each report
    // still checks the hardware stop and the original BLE connection.
    esp_task_wdt_reset();
#endif
    while(ms>0){
      if(!active())return false;
      int tick=ms>8?8:ms;
      delay(tick);ms-=tick;
    }
    return active();
  }
  bool write(Hid::Port port,uint8_t* value,bool release){
    if(!permitted()||conn==0xffff||iface==ESP_GATT_IF_NONE||connection.load()!=conn||
       gattIf.load()!=iface||subscriptionState().observed.linkGeneration!=issuedLink)return false;
    if(!release&&(!active()||!stillBound()||(port==Hid::Consumer&&!consumerMode())))return false;
    auto *channel=port==Hid::Mouse?input:port==Hid::Keyboard?keyboardInput:consumerInput;
    int size=port==Hid::Mouse?4:port==Hid::Keyboard?8:2;
    return channel&&esp_ble_gatts_send_indicate(iface,conn,channel->getHandle(),size,value,false)==ESP_OK;
  }
};

static void printReceipt() {
  Serial.printf(R"({"type":"result","boot":%lu,"window":%lu,"seq":%lu,"op":"%s","accepted":%d})" "\n",
    (unsigned long)previous.boot,(unsigned long)previous.window,(unsigned long)previous.seq,previous.op,previous.ok);
#ifdef ESP_PLATFORM
  Serial.write('\n');
#endif
}

// A negative answer can release a reservation only for the next unused
// sequence in this window. A stale or replayed frame proves no such thing.
static void refuse(unsigned long b,unsigned long w,unsigned long n) {
  if (b==boot && w && w==lease.window && n && n==lease.count+1) {
    Serial.printf(R"({"type":"refused","boot":%lu,"window":%lu,"seq":%lu})" "\n",b,w,n);
  } else Serial.println("{\"type\":\"refused\"}");
}

static void process(const char* s) {
  unsigned long q,b,w,t,n;
  char op[12]={}, extra;
  char canonical[108];
  if (sscanf(s,"nav status %lu%c",&q,&extra)==1 && q) {
    snprintf(canonical,sizeof canonical,"nav status %lu",q);
    if (!strcmp(s,canonical)) status(q);
    return;
  }
  if (!strcmp(s,"nav stop") || !strcmp(s,"!")) { closeLink(); return; }
  if (sscanf(s,"nav receipt %lu %lu %lu%c",&b,&w,&n,&extra)==3) {
    snprintf(canonical,sizeof canonical,"nav receipt %lu %lu %lu",b,w,n);
    if (!strcmp(s,canonical) && previous.matches(b,w,n)) printReceipt();
    return;
  }
  if (sscanf(s,"nav restore %lu %lu %lu%c",&b,&w,&t,&extra)==3) {
    snprintf(canonical,sizeof canonical,"nav restore %lu %lu %lu",b,w,t);
    if (strcmp(s,canonical) || b!=boot || w!=lease.window || !lease.active(millis()) ||
        gate.held || digitalRead(0)==LOW || !restore.take(millis(),t)) return;
    auto m=subscriptionState(), k=subscriptionStateFor(keyboardSubscription,keyboardInput);
    if (issuedLink==m.observed.linkGeneration && restorable(m,k)) restoredLink=issuedLink;
    return;
  }
  char tag[25]={};
  if (sscanf(s,"nav target %lu %lu %24s%c",&b,&t,tag,&extra)==3) {
    snprintf(canonical,sizeof canonical,"nav target %lu %lu %s",b,t,tag);
    if (!strcmp(s,canonical) && strlen(tag)==24 && strspn(tag,"0123456789abcdef")==24 &&
        b==boot && gate.take(millis(),t)) openLink(true,tag);
    return;
  }
  if (sscanf(s,"nav resume %lu %lu%c",&b,&t,&extra)==2) {
    snprintf(canonical,sizeof canonical,"nav resume %lu %lu",b,t);
    if (!strcmp(s,canonical) && b==boot && gate.take(millis(),t)) openLink(true);
    return;
  }
  Hid::Command gesture;
  const Nav::Report* motion=nullptr;
  char payload[47]={};
  if (sscanf(s,"nav do %lu %lu %lu %lu %11s%c",&b,&w,&t,&n,op,&extra)==5) {
    snprintf(canonical,sizeof canonical,"nav do %lu %lu %lu %lu %s",b,w,t,n,op);
    motion=Nav::lookup(op);
    if(!motion){refuse(b,w,n);return;}
  } else if (sscanf(s,"nav act %lu %lu %lu %lu %11s %46s%c",&b,&w,&t,&n,op,payload,&extra)==6) {
    int size=snprintf(canonical,sizeof canonical,"nav act %lu %lu %lu %lu %s %s",b,w,t,n,op,payload);
    if(size<0||size>=sizeof canonical||!Hid::parse(op,payload,gesture)||(gesture.usage&&!consumerMode())){
      refuse(b,w,n);return;
    }
  } else return;
  const bool fine=!motion && Hid::split(gesture.step);
  const bool aim=fine && !strcmp(op,"point");
  if (fine && !aim && (!aimedWindow || aimedWindow!=w || n!=aimedSeq+1 || gesture.step!=aimedStep ||
      millis()-aimedAt>7000 || gesture.x!=aimedX || gesture.y!=aimedY || gesture.edge!=aimedEdge)){
    refuse(b,w,n);return;
  }
  if (strcmp(canonical,s) || b!=boot ||
      !lease.consume(millis(),w,t,n,stillBound() && digitalRead(0)==HIGH,
                     aim && Hid::guided(gesture.step))) {
    refuse(b,w,n);
    return;
  }
  RadioDriver driver;
  aimedWindow=0;
  bool ok=motion?submit(*motion):(Hid::perform(driver,gesture)&&stillBound());
  afterTap=ok && !motion && Hid::guided(gesture.step) && !strcmp(op,"tap");
  if(ok && aim){
    aimedWindow=w;aimedSeq=n;aimedAt=millis();
    aimedX=gesture.x;aimedY=gesture.y;aimedEdge=gesture.edge;aimedStep=gesture.step;
  }
  previous.record(b,w,n,op,ok);
  if (digitalRead(0)==LOW) { gate.stop(true); stopping=true; closeLink(); }
  else if (!ok) closeLink();
  printReceipt();
}

void loop() {
  uint32_t now=millis();
  if (pairing.load() && (int32_t)(now-pairUntil.load())>=0) closeLink();
  if (!linked.load() && !pairing.load()) stopPointerAdvertising();
  if (lease.window && (!lease.active(now) || invalidated.load() ||
      (!pairing.load() && !linked.load() && now-lease.last>1000))) closeLink();
  auto event=button.sample(now,digitalRead(0)==LOW);
  if (event==BenchButton::Press) {
    stopping=stopping || lease.window || linked.load() || pairing.load();
    if (stopping) { gate.stop(true); closeLink(); }
  }
  if (event==BenchButton::Release && !stopping) {
    if (gate.held) gate.held=false;
    else openLink(false);
  }
  if (!button.stableDown && digitalRead(0)==HIGH) stopping=false;
  static char line[112];
  static size_t used=0;
  static bool invalid=false;
  for(int i=0;i<64 && Serial.available();i++){
    char ch=Serial.read();
    if(ch=='\n'){
      line[used]=0;
      if(!invalid) process(line);
      memset(line,0,sizeof line);
      used=0;invalid=false;
    } else if(ch<' ' || ch>'~' || used>=sizeof(line)-1) invalid=true;
    else line[used++]=ch;
  }
  delay(2);
}
#endif
