#pragma once
#include <stdint.h>
#include <stdio.h>

// Active-low input. All time deltas also work across a millis() wraparound.
class Button {
 public:
  explicit Button(const char* workflow) : workflow_(workflow) {}

  void begin(uint32_t hi, uint32_t lo) {
    snprintf(boot_, sizeof boot_, "%08lx%08lx", (unsigned long)hi, (unsigned long)lo);
  }

  const char* sample(bool down, uint32_t now) {
    if (down != raw_) {
      raw_ = down;
      changed_ = now;
    }
    if (now - changed_ < 40) return nullptr;
    if (!armed_) {
      if (!down) armed_ = true;  // Never start from a button held during reset.
      return nullptr;
    }
    if (down != stable_) {
      stable_ = down;
      if (down) {
        pressed_ = now;
        held_ = false;
      } else if (!held_) {
        if (now - pressed_ >= 850) return stop();
        last_ = ++seq_;
        snprintf(line_, sizeof line_,
                 "{\"v\":1,\"origin\":\"button\",\"boot\":\"%s\",\"seq\":%lu,"
                 "\"event\":\"start\",\"workflow\":\"%s\"}",
                 boot_, (unsigned long)seq_, workflow_);
        return line_;
      }
    }
    if (down && !held_ && now - pressed_ >= 850) {
      held_ = true;
      return stop();
    }
    return nullptr;
  }

 private:
  const char* stop() {
    if (!last_) return nullptr;
    snprintf(line_, sizeof line_,
             "{\"v\":1,\"origin\":\"button\",\"boot\":\"%s\",\"seq\":%lu,"
             "\"event\":\"stop\",\"start_seq\":%lu}",
             boot_, (unsigned long)++seq_, (unsigned long)last_);
    last_ = 0;
    return line_;
  }

  const char* workflow_;
  bool raw_ = false, stable_ = false, armed_ = false, held_ = false;
  uint32_t changed_ = 0, pressed_ = 0, seq_ = 0, last_ = 0;
  char boot_[17] = {};
  char line_[224] = {};
};
