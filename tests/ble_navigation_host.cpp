#include "../firmware/BleNavigation/Navigation.h"
#include "../firmware/BleNavigation/BenchButton.h"
#include "../firmware/BleNavigation/BenchBleDiag.h"
#include <cassert>

int main() {
  Nav::Lease s;
  s.issue(1, 13, true);
  assert(!s.consume(1, 0, 13, 1, true));
  s.begin(10, 2);
  s.issue(12, 14, false);
  assert(!s.consume(13, 2, 14, 1, true));
  s.issue(15, 15, true);
  assert(s.consume(16, 2, 15, 1, true));
  assert(!s.consume(16, 2, 15, 1, true));
  s.issue(17, 16, true);
  assert(!s.consume(18, 2, 16, 2, true));
  s.issue(500, 17, true);
  assert(!s.consume(2500, 2, 17, 2, true));
  s.issue(2600, 18, true);
  assert(!s.consume(2600, 1, 18, 2, true));
  assert(!s.consume(2600, 2, 18, 2, true));
  s.issue(2700, 19, true);
  assert(!s.consume(2700, 2, 19, 2, false));
  s.issue(2800, 20, true);
  s.stop();
  assert(!s.consume(2800, 2, 20, 2, true));
  s.begin(UINT32_MAX-20, 3);
  assert(s.active(50) && !s.active(Nav::Lease::lifetime));
  // Continuous traffic outlives both the original 24 and 10-minute caps.
  for (unsigned i=1; i<=3600; ++i) {
    s.issue(i*500, i, true);
    assert(s.consume(i*500, 3, i, i, true));
  }
  assert(s.count==3600 && s.active(1800000+599999));
  s.issue(1800000+599999, 44, true);
  assert(!s.consume(1800000+600000, 3, 44, 3601, true)); // polls never renew
  s.begin(1,4);
  s.count=UINT32_MAX;
  assert(!s.active(2));
  Nav::ResumeGate request;
  request.issue(1,9,false);
  assert(!request.take(2,9));
  request.issue(20,12,true);
  assert(!request.take(10020,12));
  request.issue(UINT32_MAX-1,33,true);
  assert(request.take(2,33) && !request.take(2,33));
  request.issue(5,1,true);
  request.stop(true);
  request.stop();
  request.issue(6,1,true);
  assert(request.held && !request.take(7,1));
  assert(!Nav::lookup("click") && !Nav::lookup("tab\n") && !Nav::lookup("enter"));
  for (const auto& report: Nav::motions) {
    assert(report.bytes[0]==0);
    assert(!report.keyboard || report.bytes[1]==0);
  }
  BenchButton button;
  button.sample(1, true);
  assert(button.sample(60,true)==BenchButton::None);
  button.sample(90,false);
  assert(button.sample(145,false)==BenchButton::Ready);
  button.sample(200,true);
  assert(button.sample(255,true)==BenchButton::Press);
  button.sample(310,false);
  assert(button.sample(380,false)==BenchButton::Release);
  BenchSubscription mouse,keys;
  uint8_t enable[]={1,0};
  mouse.resetLink(); keys.resetLink();
  mouse.written(enable,2,0,false);
  assert(mouse.ready(true,true,true) && !keys.ready(true,true,true));
  keys.written(enable,2,0,false);
  assert(keys.ready(true,true,true) && !keys.ready(false,true,true));
  keys.written(enable,1,0,false);
  assert(keys.invalid && !keys.ready(true,true,true));
  keys.resetLink();
  assert(!keys.invalid && !keys.ready(true,true,true));
  keys.written(enable,2,0,false);
  assert(keys.ready(true,true,true));
}
