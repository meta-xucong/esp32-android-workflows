// Run the production button logic with bounce, a long press and timer rollover.
#include "../firmware/PhoneFlowButton/Button.h"
#include <assert.h>

int main() {
  Button button("cross_platform_review");
  button.begin(1, 2);
  for (const char* p = "info"; *p; ++p) assert(!button.receive(*p));
  assert(button.receive('\n'));
  for (const char* p = "info-extra\n"; *p; ++p) assert(!button.receive(*p));
  assert(!button.sample(true, 0));
  assert(!button.sample(true, 900));
  assert(!button.sample(false, 920));
  assert(!button.sample(false, 970));
  assert(!button.sample(true, 1000));
  assert(!button.sample(false, 1004));
  assert(!button.sample(true, 1008));
  assert(!button.sample(true, 1050));
  assert(!button.sample(false, 1160));
  const char* first = button.sample(false, 1200);
  assert(first);
  puts(first);
  assert(!button.sample(false, 1250));
  assert(!button.sample(true, 0xFFFFFF00u));
  assert(!button.sample(true, 0xFFFFFF40u));
  const char* stop = button.sample(true, 700);
  assert(stop);
  puts(stop);
  assert(!button.sample(true, 1200));
  assert(!button.sample(false, 1210));
  assert(!button.sample(false, 1260));

  Button busy("cross_platform_review");
  busy.begin(1, 2);
  busy.sample(false, 50);
  for (unsigned t = 100; t <= 500; t += 200) {
    busy.sample(true, t);
    busy.sample(true, t + 50);
    busy.sample(false, t + 100);
    assert(busy.sample(false, t + 150));
  }
  for (const char* p = "busy other 3 1\nbusy 0000000100000002 3 2\nbusy 0000000100000002 3 1\n"; *p; ++p)
    busy.receive(*p);
  busy.sample(true, 800);
  busy.sample(true, 860);
  const char* corrected = busy.sample(true, 1800);
  assert(corrected && strstr(corrected, "\"start_seq\":2}"));
  return 0;
}
