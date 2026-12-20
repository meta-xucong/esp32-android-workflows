// Run the production button logic with bounce, a long press and timer rollover.
#include "../firmware/PhoneFlowButton/Button.h"
#include <assert.h>

int main() {
  Button button("cross_platform_review");
  button.begin(1, 2);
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
  return 0;
}
