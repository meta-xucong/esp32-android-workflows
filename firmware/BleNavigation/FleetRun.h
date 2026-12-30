#pragma once

struct FleetDriver {
  FleetPort& p;
  Fleet::Job& job;
  uint32_t revision;
  bool same()const{
    return p.usable() && p.generation==job.generation && p.conn==job.conn && p.iface==job.iface;
  }
  bool active()const{
    return same() && !panicStop && !p.cancel && p.changes==revision && digitalRead(0)==HIGH;
  }
  bool wait(int ms){
    while(ms>0){
      if(!active())return false;
      int tick=ms>8?8:ms;delay(tick);ms-=tick;
    }
    return active();
  }
  bool write(Hid::Port port,uint8_t* value,bool release){
    auto* c=port==Hid::Mouse?input:port==Hid::Keyboard?keyboardInput:consumerInput;
    if(!c)return false;
    return p.flow.send(release,[&](){return release?same():active();},[&](){
      if(p.congested)return Fleet::Submit::full;
      // The bundled Bluedroid rejects a full L2CAP queue synchronously,
      // before handing the packet to BTC. Never broadcast with notify().
      auto rc=esp_ble_gatts_send_indicate(job.iface,job.conn,c->getHandle(),
        port==Hid::Mouse?4:port==Hid::Keyboard?8:2,value,false);
      if(rc==ESP_OK)return Fleet::Submit::queued;
      p.lastError=rc;
      return rc==ESP_FAIL?Fleet::Submit::full:Fleet::Submit::failed;
    },[](unsigned ms){delay(ms);});
  }
};
static void fleetWorker(void* arg){
  auto& p=*static_cast<FleetPort*>(arg);
  while(true){
    ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
    auto& j=p.job;
    FleetDriver d{p,j,p.observed};
    const uint32_t started=millis();
    p.flow=Fleet::Flow();p.lastError=0;
    bool ok=false;
    if(d.active()){
      if(j.named){
        uint8_t bytes[8]={};memcpy(bytes,j.named->bytes,sizeof bytes);
        ok=Hid::press(d,j.named->keyboard?Hid::Keyboard:Hid::Mouse,bytes,38);
      }else ok=Hid::perform(d,j.hid);
    }
    p.sent=ok&&d.active();
    p.elapsed=millis()-started;
    p.cause=p.sent?0:p.flow.timeout?1:!d.same()?2:p.changes!=d.revision?3:!d.active()?4:5;
    p.done=true;
  }
}
static bool fleetTasks(){
  for(auto& p:lanes)
    if(xTaskCreate(fleetWorker,"pfHid",4096,&p,2,&p.worker)!=pdPASS)return false;
  return true;
}
static void closePort(FleetPort& p,bool dropKeep){
  p.pending=false;p.cancel=true;
  if(dropKeep)p.session.keepMs=0;
  if(p.busy)return; // Let a possible held key release on its original link.
  p.session.reset();
  p.permit=false;
  if(p.connected()){
    if(!p.closing){
      p.closing=true;p.failed=true;
      server->disconnect(p.conn.load());
    }
  }else{
    p.closing=false;p.secure=false;p.failed=false;p.fresh=false;
  }
}
static bool allIdle(){
  for(auto& p:lanes)if(p.busy||p.connected()||p.pending)return false;
  return true;
}
static void haltFleet(){
  panicStop=true;physical=standby=-1;
  if(pairing.exchange(false))stopPointerAdvertising();
  for(auto& p:lanes)closePort(p,true);
}
static bool beginPeer(FleetPort& p,bool fresh){
  if(!bootReady||panicStop||p.connected()||p.pending||p.busy||p.closing||!p.tag[0])return false;
  BondRoute::Peer chosen;
  if(!fresh&&!lookupBond(p.tag,chosen))return false;
  p.session.open(millis(),nonce());
  portENTER_CRITICAL(&bleDiagMux);
  p.expected=chosen;p.failed=false;p.cancel=false;p.secure=false;p.permit=false;
  p.fresh=fresh;p.until=millis()+(fresh?90000:20000);p.pending=true;
  portEXIT_CRITICAL(&bleDiagMux);
  return true;
}
static void maintainPort(FleetPort& p,uint32_t now){
  if(p.session.keepMs&&!p.session.kept(now))p.session.keepMs=0;
  if(p.busy && p.done){
    const bool ok=p.sent&&!p.cancel&&p.generation==p.job.generation;
    p.session.finish(p.job,boot,now,ok);
    p.busy=false;p.job=Fleet::Job();
    if(!ok)p.failed=true;
  }
  p.session.expire(now);
  if(p.pending && !p.waiting(now))p.failed=true;
  if(p.connected() && !p.permit && !p.failed){
    if(int32_t(now-p.connectedAt)>15000)p.failed=true;
    else if(p.secure && int32_t(now-p.nextVerify)>=0){
      // A newly enrolled central must be present in the authenticated
      // bond list with this exact tag before its input route is enabled.
      auto generation=p.generation.load();
      BondRoute::Peer verified;
      if(lookupBond(p.tag,verified)){
        portENTER_CRITICAL(&bleDiagMux);
        if(generation==p.generation && p.secure && !p.failed && verified.accepts(p.remote))p.permit=true;
        portEXIT_CRITICAL(&bleDiagMux);
        if(p.usable()){
          // Ask each central for a low-latency HID interval. Keep working
          // with its chosen parameters if the central declines.
          esp_ble_conn_update_params_t params{};
          memcpy(params.bda,p.remote,6);
          params.min_int=9;params.max_int=15;params.latency=0;params.timeout=500;
          esp_ble_gap_update_conn_params(&params);
        }
      }
      p.nextVerify=now+350;
    }
  }
  if(p.failed||panicStop||p.cancel|| (p.session.lease.window&&!p.session.lease.active(now))){
    const bool first=!p.closing;
    closePort(p,false);
    if(!p.connected()&&!p.busy){
      if(first||!p.retryAt)p.retryAt=now+6000;
      p.cancel=false;
    }
  }
  if(!p.connected()&&!p.pending&&!p.busy&&!p.closing&&p.session.kept(now)&&!panicStop&&physical<0&&
     int32_t(now-p.retryAt)>=0){
    p.retryAt=now+30000;
    beginPeer(p,false);
  }
}
static void maintainRadio(){
  const auto now=millis();
  for(auto& p:lanes)maintainPort(p,now);
  if(physical>=0&&int32_t(physicalUntil-now)<=0)physical=standby=-1;
  const bool want=!panicStop&&!handshake()&&(lanes[0].waiting(now)||lanes[1].waiting(now));
  if(want && !pairing && pointerAdvReady() && int32_t(now-nextAdvert)>=0){
    nextAdvert=now+280;pairing=true;startPointerAdvertising();
  }else if(!want && pairing.exchange(false))stopPointerAdvertising();
}
static void physicalButton(){
  static bool stopping=false;
  bool down=digitalRead(0)==LOW;
  // Latch the intent before a worker observes BOOT and releases its link.
  if(down&&(!allIdle()||pairing))stopping=true;
  const auto event=button.sample(millis(),down);
  if(event==BenchButton::Press){
    stopping=stopping||!allIdle()||pairing;
    if(stopping)haltFleet();
  }
  if(event==BenchButton::Release && !stopping){
    if(panicStop)panicStop=false;
    else if(physical>=0&&int32_t(physicalUntil-millis())>0&&allIdle()){
      int i=physical,other=standby;
      physical=standby=-1;
      if(other>=0&&other!=i&&beginPeer(lanes[other],false))
        lanes[other].until=millis()+90000;
      beginPeer(lanes[i],true);
    }
  }
  if(!button.stableDown && digitalRead(0)==HIGH)stopping=false;
}
