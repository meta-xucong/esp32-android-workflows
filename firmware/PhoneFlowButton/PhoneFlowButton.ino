#include <Arduino.h>
#include <esp_random.h>
#include "Button.h"

#ifndef PHONEFLOW_BUTTON_PIN
#define PHONEFLOW_BUTTON_PIN 0
#endif

static constexpr char preset[] = "cross_platform_review";
Button button(preset);

void setup() {
  pinMode(PHONEFLOW_BUTTON_PIN, INPUT_PULLUP);
  Serial.begin(115200);
  button.begin(esp_random(), esp_random());
}

void loop() {
  for (int i = 0; i < 64 && Serial.available(); ++i) {
    if (button.receive((char)Serial.read())) {
      // Optional bench command. It cannot generate a press or trigger a workflow.
      Serial.printf("{\"v\":1,\"event\":\"info\",\"firmware\":\"phoneflow-m6\","
                    "\"workflow\":\"%s\",\"gpio\":%d,\"flash_mb\":%u,\"psram_mb\":%u}\n",
                    preset, PHONEFLOW_BUTTON_PIN, ESP.getFlashChipSize() >> 20,
                    ESP.getPsramSize() >> 20);
    }
  }
  const char* event = button.sample(digitalRead(PHONEFLOW_BUTTON_PIN) == LOW, millis());
  if (event) Serial.println(event);
  delay(5);
}
