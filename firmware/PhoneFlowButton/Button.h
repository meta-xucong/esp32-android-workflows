#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>

// Active-low input. All time deltas also work across a millis() wraparound.
class Button {
 public:
  explicit Button(const char* workflow) : workflow_(workflow) {}

  void begin(uint32_t hi, uint32_t lo) {
    snprintf(boot_, sizeof boot_, "%08lx%08lx", (unsigned long)hi, (unsigned long)lo);
  }

  // A busy response can repair the last target, but cannot initiate an action.
  bool receive(char ch) {
    if (ch != '\n') {
      if (used_ < sizeof response_ - 1) response_[used_++] = ch;
      else overflow_ = true;
      return false;
    }
    response_[used_] = 0;
    const bool info = !overflow_ && used_ == 4 && strcmp(response_, "info") == 0;
    unsigned long rejected, active;
    char boot[17], extra;
    if (!overflow_ && sscanf(response_, "busy %16s %lu %lu %c", boot, &rejected, &active, &extra) == 3
        && strcmp(boot, boot_) == 0 && rejected == last_ && active > 0 && active < rejected) {
      last_ = (uint32_t)active;
    }
    used_ = 0;
    overflow_ = false;
    return info;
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
  char response_[64] = {};
  unsigned used_ = 0;
  bool overflow_ = false;
};
