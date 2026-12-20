#include <Arduino.h>
#include <esp_random.h>
#include "Button.h"

#ifndef PHONEFLOW_BUTTON_PIN
#define PHONEFLOW_BUTTON_PIN 0
#endif

Button button("cross_platform_review");

void setup() {
  pinMode(PHONEFLOW_BUTTON_PIN, INPUT_PULLUP);
  Serial.begin(115200);
  button.begin(esp_random(), esp_random());
}

void loop() {
  for (int i = 0; i < 64 && Serial.available(); ++i) button.receive((char)Serial.read());
  const char* event = button.sample(digitalRead(PHONEFLOW_BUTTON_PIN) == LOW, millis());
  if (event) Serial.println(event);
  delay(5);
}
