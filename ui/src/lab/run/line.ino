// Follow the black line.
// Swap pins 2 and 3 to reverse the left motor.
const int IN1 = 2, IN2 = 3, IN3 = 4, IN4 = 7;
const int ENA = 5, ENB = 6;
const int leftSensor = 8, middleSensor = 9, rightSensor = 12;

void setup() {
  for (int pin = 2; pin <= 7; pin++) pinMode(pin, OUTPUT);
  pinMode(leftSensor, INPUT);
  pinMode(middleSensor, INPUT);
  pinMode(rightSensor, INPUT);
  Serial.begin(9600);
}

void drive(int left, int right) {
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  digitalWrite(IN3, HIGH);
  digitalWrite(IN4, LOW);
  analogWrite(ENA, left);
  analogWrite(ENB, right);
}

void loop() {
  int left = digitalRead(leftSensor);
  int right = digitalRead(rightSensor);
  int speed = digitalRead(middleSensor) ? 115 : 85;
  int turn = (right - left) * 54;
  drive(speed + turn, speed - turn);
  Serial.println(turn);
  delay(10);
}
