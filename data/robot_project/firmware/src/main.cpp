// Drives the rover: takes speeds over WiFi, and sends back distance, wheel counts and battery voltage.
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include "pins.h"
#include "secrets.h"

const int PORT = 4210;
const float VOLTS_PER_STEP = 3.3 / 4095.0;
const float DIVIDER = 3.0;  // two resistors bring the battery voltage into the range of the pin

WiFiUDP udp;
long leftTicks = 0;
volatile long rightTicks = 0;

void IRAM_ATTR onLeftSlot() { leftTicks++; }

void IRAM_ATTR onRightSlot() { rightTicks++; }

void setMotor(int speedPin, int directionPin, int speed) {
  speed = constrain(speed, -255, 255);
  digitalWrite(directionPin, speed >= 0 ? HIGH : LOW);
  analogWrite(speedPin, abs(speed));
}

void drive(int left, int right) {
  setMotor(LEFT_MOTOR_SPEED, LEFT_MOTOR_DIR, left);
  setMotor(RIGHT_MOTOR_SPEED, RIGHT_MOTOR_DIR, right);
}

float distance() {
  digitalWrite(TRIGGER, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIGGER, LOW);
  unsigned long echo = pulseIn(ECHO, HIGH, 25000);
  return echo * 0.000343 / 2.0;  // metres: sound goes there and back
}

float batteryVolts() { return analogRead(BATTERY) * VOLTS_PER_STEP * DIVIDER; }

void setup() {
  Serial.begin(115200);
  pinMode(LEFT_MOTOR_SPEED, OUTPUT);
  pinMode(LEFT_MOTOR_DIR, OUTPUT);
  pinMode(RIGHT_MOTOR_SPEED, OUTPUT);
  pinMode(RIGHT_MOTOR_DIR, OUTPUT);
  pinMode(TRIGGER, OUTPUT);
  pinMode(ECHO, INPUT);
  pinMode(STOP_BUTTON, INPUT_PULLUP);
  pinMode(LEFT_ENCODER, INPUT_PULLUP);
  pinMode(RIGHT_ENCODER, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(LEFT_ENCODER), onLeftSlot, FALLING);
  attachInterrupt(digitalPinToInterrupt(RIGHT_ENCODER), onRightSlot, FALLING);
  WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
  udp.begin(PORT);
}

void loop() {
  if (udp.parsePacket() > 0) {
    int left = udp.parseInt();
    int right = udp.parseInt();
    drive(left, right);
  }
  if (digitalRead(STOP_BUTTON) == LOW) {
    drive(0, 0);
  }
  if (WiFi.status() == WL_CONNECTED) {
    udp.beginPacket(COMPUTER, PORT);
    udp.printf("%.3f %ld %ld %.2f\n", distance(), leftTicks, rightTicks, batteryVolts());
    udp.endPacket();
  }
  delay(50);
}
