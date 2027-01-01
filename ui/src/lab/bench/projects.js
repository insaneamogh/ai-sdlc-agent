import { boards } from './boards';
import { boardPins, catalog, endpoint, part } from './circuit';

const power = 'board.V', ground = 'board.GND';
const lamp = [part('led'), part('resistor')];
const leads = [['board.9', 'resistor.a'], ['resistor.b', 'led.anode'], ['led.cathode', ground]];
const button = [...lamp, part('button')];
const switches = [['board.2', 'button.a'], ['button.b', ground]];
const push = [...leads, ...switches];
const on = s => s.circuit.readings.led?.current > .001 && !s.circuit.readings.led.dead;
const off = s => s.circuit.readings.led?.current === 0 && !s.circuit.readings.led.dead;
const pressed = s => s.circuit.parts.find(p => p.type === 'button')?.pressed;
const task = (text, check) => ({ text, check });
const blink = `const int lamp = 9;

void setup() {
  pinMode(lamp, OUTPUT);
  Serial.begin(9600);
}

void loop() {
  digitalWrite(lamp, HIGH);
  Serial.println(1);
  delay(500);
  digitalWrite(lamp, LOW);
  Serial.println(0);
  delay(500);
}`;
const poll = `void setup() {
  pinMode(2, INPUT_PULLUP);
  pinMode(9, OUTPUT);
}

void loop() {
  bool down = digitalRead(2) == LOW;
  digitalWrite(9, down);
  delay(10);
}`;
const servo = `#include <Servo.h>
Servo arm;

void setup() {
  arm.attach(9);
  Serial.begin(9600);
}

void loop() {
  int angle = map(analogRead(A0), 0, 1023, 0, 180);
  arm.write(angle);
  Serial.println(arm.read());
  delay(20);
}`;
const arm = [part('servo'), part('pot'), part('supply')];
const signal = [['supply.+', 'servo.V'], ['supply.-', 'servo.GND'], ['board.9', 'servo.signal'],
  [power, 'pot.V'], ['pot.wiper', 'board.14'], ['pot.GND', ground]];
const common = ['supply.-', ground];
const project = (id, title, beginner, experienced, parts, wires, code, tasks, focus) =>
  ({ id, title, goal: { new: beginner, experienced }, parts, wires, code, tasks, focus: focus || parts[0].id });

export const projects = [
  project('blink', 'Blink an LED',
    'Run the sketch. Pin 9 turns the light on and off. The resistor keeps the current small enough to protect it.',
    'Switch D9 every 500 ms. Estimate the on current with I = (5 − 1.9) / (220 + 25 + 5) A.',
    lamp, leads, blink, [
      task('Light the LED.', on),
      task('Watch it switch off.', s => off(s) && s.circuit.readings.led.peak > .001),
    ]),
  project('button', 'Read a button',
    'Press the button to light the LED. The board holds pin 2 high until the button connects it to ground.',
    'INPUT_PULLUP adds 30 kΩ to Vcc in this model. Closing the active-low switch sinks about 167 µA.',
    button, push, poll, [
      task('Press the button and light the LED.', s => pressed(s) && on(s)),
      task('Release the button to turn it off.', s => !pressed(s) && off(s) && s.events.digitalRead === 1 && s.circuit.readings.led.peak > .001),
    ], 'button'),
  project('fade', 'Fade with PWM',
    'The pin switches on and off very fast. More time on makes the light look brighter.',
    'D9 supports pulse width modulation. Compare average LED current at low and high duty cycles. Peak current stays fixed.',
    lamp, leads, `int level = 0;
int change = 5;

void setup() {
  Serial.begin(9600);
}

void loop() {
  analogWrite(9, level);
  Serial.println(level);
  level += change;
  if (level == 0 || level == 255) change = -change;
  delay(25);
}`, [
      task('Reach a dim level below 3 mA.', s => on(s) && s.circuit.readings.led.current < .003),
      task('Reach a bright level above 10 mA.', s => on(s) && s.circuit.readings.led.current > .01),
    ]),
  project('night', 'Build a night light',
    'Slide the light level down. The sensor resists current more in the dark. Pin A0 sees a lower voltage.',
    'A 10 kΩ divider feeds the 10-bit ADC. At 10 lux the LDR is 10 kΩ. The threshold is 512 counts.',
    [...lamp, part('ldr'), part('resistor', 'divider', { ohms: 10000 })],
    [...leads, [power, 'ldr.a'], ['ldr.b', 'board.14'], ['ldr.b', 'divider.a'], ['divider.b', ground]],
    `void setup() {
  pinMode(9, OUTPUT);
  Serial.begin(9600);
}

void loop() {
  int light = analogRead(A0);
  Serial.println(light);
  digitalWrite(9, light < 512);
  delay(50);
}`, [
      task('Keep the LED off in bright light.', s => off(s) && s.events.analogRead > 600),
      task('Turn it on below 10 lux.', s => on(s) && s.events.analogRead < 512),
    ], 'ldr'),
  project('distance', 'Sound a distance alarm',
    'Move the obstacle closer. The sensor times a sound on its way out and back. The buzzer turns on within 20 cm.',
    'Trigger the HC-SR04 for 10 µs. Distance is echo width × 343 m/s ÷ 2. Avoid feeding a 5 V echo directly into an ESP32.',
    [part('sonar'), part('buzzer')], [[power, 'sonar.V'], ['sonar.GND', ground], ['board.7', 'sonar.trig'],
      ['sonar.echo', 'board.8'], ['board.9', 'buzzer.+'], ['buzzer.-', ground]],
    `void setup() {
  pinMode(7, OUTPUT);
  pinMode(8, INPUT);
  Serial.begin(9600);
}

void loop() {
  digitalWrite(7, HIGH);
  delayMicroseconds(10);
  digitalWrite(7, LOW);
  long us = pulseIn(8, HIGH, 30000);
  float cm = us * 0.0343 / 2;
  Serial.println(cm);
  if (cm > 0 && cm < 20) tone(9, 880);
  else noTone(9);
  delay(70);
}`, [
      task('Measure more than 20 cm.', s => s.plot.at(-1) > 20 && !s.circuit.readings.buzzer?.hz),
      task('Move closer until the buzzer runs.', s => s.circuit.readings.buzzer?.hz > 0 && s.plot.at(-1) < 20),
    ]),
  project('servo', 'Steer a servo',
    'Turn the knob. The board reads its position and tells the small motor where to point.',
    'Map 0 to 1023 ADC counts to a 0° to 180° servo command. The simulated shaft is limited to 360°/s.',
    arm, [...signal, common], servo, [
      task('Turn the arm below 30°.', s => s.circuit.pins[9]?.servo < 30 && s.circuit.readings.servo?.angle < 30),
      task('Turn the arm past 150°.', s => s.circuit.readings.servo?.angle > 150),
    ], 'pot'),
  project('motor', 'Reverse a motor',
    'The board tells a motor driver which way to turn. A separate supply gives the motor the current it needs.',
    'An enabled H-bridge reverses the armature voltage. Compare stall current with I = (V − Kₑω) / R as speed rises.',
    [part('motor'), part('bridge'), part('supply')], [['supply.+', 'bridge.V'], ['supply.-', 'bridge.GND'], common,
      ['board.7', 'bridge.IN1'], ['board.8', 'bridge.IN2'], ['bridge.OUT1', 'motor.+'], ['bridge.OUT2', 'motor.-']],
    `void setup() {
  pinMode(7, OUTPUT);
  pinMode(8, OUTPUT);
}

void loop() {
  digitalWrite(7, HIGH);
  digitalWrite(8, LOW);
  delay(1500);
  digitalWrite(7, LOW);
  digitalWrite(8, HIGH);
  delay(1500);
}`, [
      task('Spin forward.', s => s.circuit.readings.motor?.speed > 50),
      task('Reverse the shaft.', s => s.circuit.readings.motor?.speed < -50),
    ]),
  project('interrupt', 'Count button presses',
    'A press interrupts the main program. Ignore extra signals for 40 milliseconds so a shaky contact counts once.',
    'A falling edge on INT0 runs the handler. Unsigned subtraction tolerates millis() rollover. Test the debounce window with two presses.',
    button, push, `volatile unsigned long last = 0;
volatile byte count = 0;

void hit() {
  unsigned long now = millis();
  if (now - last >= 40 || count == 0) {
    last = now;
    count++;
  }
}

void setup() {
  pinMode(2, INPUT_PULLUP);
  pinMode(9, OUTPUT);
  attachInterrupt(digitalPinToInterrupt(2), hit, FALLING);
  Serial.begin(9600);
}

void loop() {
  digitalWrite(9, count % 2);
  Serial.println(count);
  delay(20);
}`, [
      task('Press once to light the LED.', s => s.events.interrupts && on(s)),
      task('Release, then press again to turn it off.', s => s.get('count') >= 2 && off(s)),
    ], 'button'),
  project('millis', 'Blink and read together',
    'Check the clock instead of waiting. Press the button while the light blinks. Look for a 0 in the monitor.',
    'Poll D2 between 500 ms deadlines. Unsigned elapsed time keeps the loop responsive across timer rollover.',
    button, push, `unsigned long last = 0;
unsigned long report = 0;
bool lit = false;

void setup() {
  pinMode(9, OUTPUT);
  pinMode(2, INPUT_PULLUP);
  Serial.begin(9600);
}

void loop() {
  unsigned long now = millis();
  if (now - last >= 500) {
    last = now;
    lit = !lit;
    digitalWrite(9, lit);
  }
  if (now - report >= 25) {
    report = now;
    Serial.println(digitalRead(2));
  }
}`, [
      task('Light the LED using the clock.', s => on(s) && s.events.millis && !s.events.delay),
      task('Read a press while the LED is on.', s => pressed(s) && on(s) && s.plot.at(-1) === 0),
    ], 'button'),
  project('rescue', 'Find the fault · Burned LED',
    'Run once. Remove the wire from pin 9 to the LED. Route it through the resistor. Select the LED and replace it.',
    'The LED opens above 20 mA. Insert the 220 Ω resistor in series from D9 to the anode and replace the failed LED.',
    lamp, [['board.9', 'led.anode'], ['led.cathode', ground]], blink, [
      task('Light a working LED below 20 mA.', s => on(s) && s.circuit.readings.led.current < .02 && !s.circuit.faults.length),
    ]),
  project('ground', 'Find the fault · Silent servo',
    'The board and motor need the same zero point. Add a wire from the minus side of the supply to GND on the board.',
    'The control signal has no shared reference. Bond the external supply return to MCU ground.',
    arm, signal, servo, [
      task('Share ground and move the arm.', s => !s.circuit.faults.length && s.circuit.readings.servo?.angle > 15),
    ], 'servo'),
  project('blocked', 'Find the fault · Slow button',
    'A long wait makes the board miss presses. Shorten the wait to 20 milliseconds or less, then press the button.',
    'The blocking call limits polling to 0.5 Hz. Reduce the delay to 20 ms or less, or use a non-blocking loop.',
    button, push, poll.replace('delay(10)', 'delay(2000)'), [
      task('Read a press with a wait of at most 20 ms.', s => pressed(s) && on(s) && s.events.digitalRead === 0 && (s.events.delay || 0) <= 20),
    ], 'button'),
];

export function loadProject(project) {
  const { id, parts, wires, code, focus } = project;
  return { id, parts: parts.map(p => ({ ...p })), wires: wires.map(w => [...w]), code, focus, board: 'uno', burnt: [] };
}

const key = 'lab.bench';

export function openProject(wanted) {
  const find = id => projects.find(p => p.id === id);
  let project = find(wanted);
  try {
    project ||= find(localStorage.getItem(key + '.last'));
    const legacy = () => JSON.parse(localStorage.getItem(key));
    project ||= find(legacy()?.id) || projects[0];
    const saved = JSON.parse(localStorage.getItem(key + '.' + project.id)) || legacy();
    if (saved?.id === project.id && boards[saved.board] && Array.isArray(saved.parts) &&
      saved.parts.every(p => catalog[p.type]) && Array.isArray(saved.burnt) &&
      Array.isArray(saved.wires) && typeof saved.code === 'string') return saved;
  } catch { /* Storage can be unavailable. */ }
  return loadProject(project || projects[0]);
}

export function saveProject(config) {
  localStorage.setItem(key + '.' + config.id, JSON.stringify(config));
  localStorage.setItem(key + '.last', config.id);
}

export function changeBoard(config, board) {
  const valid = boardPins(boards[board]);
  const removed = config.wires.filter(w => w.some(k => k.startsWith('board.') && !valid.includes(k.slice(6))));
  if (removed.length) {
    const list = removed.map(w => w.map(k => endpoint(boards[config.board], k)).join(' — '));
    if (!window.confirm('Switch to ' + boards[board].name + ' and remove these wires?\n' + list.join('\n'))) return;
  }
  return { ...config, board, wires: config.wires.filter(w => !removed.includes(w)) };
}

export function checkTasks(project, runtime, done = []) {
  return project.tasks.map(({ check }, i) => !!(done[i] || check(runtime)));
}
