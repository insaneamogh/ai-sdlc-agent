import { beforeAll, describe, expect, it, vi } from 'vitest';
import load from '@mujoco/mujoco';
import React from 'react';
import { renderToString } from 'react-dom/server';
import lineCode from './line.ino?raw';
import { Controls } from '../Stage';
import Run, { LiveReadings, Loose, Notices, Source } from './Run';
import { guesses, Session, settle } from './session';
import { jointsOf, START } from './wired';

let mj;
beforeAll(async () => { mj = await load(); });
const none = { xml: '', meshes: {} };

const motor = (id, side, a, b, speed) => ({ kind: 'motor', id, name: id, side, how: 'bridge', back: false, pins: { a, b, speed }, why: 'by its name', file: 'r.ino', line: 1 });
const eye = (side, pin) => ({ kind: 'eye', side, name: `${side}Sensor`, pins: { signal: pin }, analog: false, file: 'r.ino', line: 1 });
const base = { form: 'rover', follows: '', listens: false, moves: [{ name: 'go', left: 1, right: 1 }], title: 'Robot' };
const BOTH = [motor('m1', 'left', 2, 3, 5), motor('m2', 'right', 4, 7, 6)];
const DRIVE = `void wheels(int l, int r) { digitalWrite(2, l > 0); digitalWrite(3, l < 0); digitalWrite(4, r > 0); digitalWrite(7, r < 0); analogWrite(5, abs(l)); analogWrite(6, abs(r)); }
void setup() { for (int i = 2; i < 8; i++) pinMode(i, OUTPUT); pinMode(10, OUTPUT); pinMode(11, INPUT); Serial.begin(9600); }\n`;
const play = (program, options, seconds) => { const s = new Session(mj, { files: {}, ...program }, none, { cost: 40, ...options }); s.start(); while (s.time < seconds && s.status === 'running') { s.tick(); s.progress(); } return s; };

describe('a program from outside on the simulated robot', () => {
  it('drives, turns and stops through its pins', () => {
    const s = play({ code: `${DRIVE}void loop() { wheels(150, 150); delay(1500); wheels(0, 0); while (true) {} }`, machine: { ...base, parts: BOTH } }, { place: 'empty' }, 3);
    const [x, y] = s.machine.under(0, 0);
    expect(x).toBeGreaterThan(0.35);
    expect(Math.abs(y)).toBeLessThan(0.1);
    expect(Math.abs(s.machine.now[0])).toBeLessThan(0.02);
    s.free();
    const t = play({ code: `${DRIVE}void loop() { wheels(-130, 130); }`, machine: { ...base, parts: BOTH } }, { place: 'empty' }, 1);
    expect(t.machine.heading).toBeGreaterThan(40);
    t.free();
  });
  it('measures a wall with trigger and echo, and hears nothing in an empty place', () => {
    const code = `${DRIVE}void loop() { digitalWrite(10, HIGH); delayMicroseconds(10); digitalWrite(10, LOW); long t = pulseIn(11, HIGH, 30000); Serial.println(t / 58); delay(60); }`;
    const machine = { ...base, parts: [...BOTH, { kind: 'sonar', name: '', side: 'front', pins: { trig: 10, echo: 11 }, file: 'r.ino', line: 1 }] };
    const near = play({ code, machine }, { place: 'wall' }, 0.5);
    const cm = Number(near.sketch.serial.trim().split('\n').pop());
    expect(Math.abs(cm - 100 * near.machine.look(0))).toBeLessThan(3);
    const empty = play({ code, machine }, { place: 'empty' }, 0.5);
    expect(empty.sketch.serial.trim().split('\n').pop()).toBe('0');
    near.free(); empty.free();
  });
  // Its sensors say LOW on black, which nothing in the code names. The lab has to find out by trying.
  const line = { ...base, follows: 'line', parts: [...BOTH, eye('left', 8), eye('middle', 9), eye('right', 12)] };
  const follow = `${DRIVE}void loop() { bool l = digitalRead(8) == LOW, m = digitalRead(9) == LOW, r = digitalRead(12) == LOW;
    if (l && !r) wheels(20, 130); else if (r && !l) wheels(130, 20); else if (m) wheels(120, 120); else wheels(90, 90); }`;
  it('drives the bundled line follower, plots corrections and loses the line with reversed pins', async () => {
    const program = { code: lineCode, files: {}, machine: line };
    const best = await settle(mj, program, none);
    expect(best.works).toBe(true);
    const s = play(program, { wiring: best.wiring, cost: 16 }, 30);
    expect(s.progress().gone).toBeGreaterThan(s.progress().whole);
    expect(s.progress().off).toBeLessThan(0.08);
    expect(s.sketch.plot).toContain(0);
    expect(s.sketch.plot.some(v => v !== 0)).toBe(true);
    s.free();
    const reversed = lineCode.replace('IN1 = 2, IN2 = 3', 'IN1 = 3, IN2 = 2');
    const broken = play({ ...program, code: reversed }, { wiring: best.wiring }, 4);
    expect(broken.progress().gone).toBeLessThan(0.3);
    broken.free();
  });
  it('finds the wiring that lets a line follower do its job', async () => {
    const program = { code: follow, files: {}, machine: line };
    const best = await settle(mj, program, none);
    expect(best.works).toBe(true);
    expect(best.wiring.dark).toBe(0);
    const s = play(program, { wiring: best.wiring }, 12);
    expect(s.progress().gone).toBeGreaterThan(1.5);
    s.free();
  });
  it('shows the verdict only for the program and wiring actually tested', async () => {
    const program = { code: follow, files: {}, machine: line };
    const wiring = { ...START, dark: 0 };
    const found = { ...await settle(mj, program, none, { wiring }), code: follow };
    const render = props => renderToString(React.createElement(Loose, { machine: line, wiring, found, code: follow, ...props }));
    expect(render({})).toContain('passed the course test');
    expect(render({ code: DRIVE })).toContain('Test this wiring');
    expect(render({ wiring: START })).toContain('Test this wiring');
    const s = new Session(mj, program, none, { wiring, paused: true });
    s.advance(.1);
    expect(s.status).toBe('paused');
    expect(s.time).toBe(0);
    s.free();
  });
  it('opens the editor at executable code after the header', () => {
    const program = { main: 'r.ino', code: '// intro\nint x;\nvoid setup(){}\nvoid loop(){}', texts: { 'wheel.h': '// header\nint speed;' } };
    const render = jump => renderToString(React.createElement(Source, { program, code: program.code, status: 'ready', jump, changeCode: () => {} }));
    expect(render()).toContain('Esc, then Tab leaves the editor');
    expect(render()).toMatch(/data-line="3"[^>]*bg-brand/);
    expect(render({ file: 'r.ino', line: 4 })).toMatch(/data-line="4"[^>]*bg-brand/);
    const header = render({ file: 'wheel.h', line: 2 });
    expect(header).toContain('wheel.h');
    expect(header).toMatch(/data-line="2"[^>]*bg-brand/);
  });
  it('keeps the longest clean run even if both wirings crash', async () => {
    const code = follow.replace('bool l', 'if(millis()>6000){int a[1]; a[2]=1;} bool l');
    const best = await settle(mj, { code, machine: line }, none);
    expect(best.works).toBe(false);
    expect(best.wiring.dark).toBe(0);
    expect(best.score).toBeGreaterThan(.8);
  });
  it('credits a clean run with skipped commands', async () => {
    const code = '#include <Panel.h>\n' + follow.replace('Serial.begin(9600);', 'TCCR0B=1;');
    const best = await settle(mj, { code, machine: line }, none, { wiring: { ...START, dark: 0 } });
    expect(best.works).toBe(true);
  });
  it('finishes a full lap before the time limit', async () => {
    const code = follow.replaceAll('130', '180').replaceAll('120', '160').replaceAll('90', '110');
    const best = await settle(mj, { code, machine: line }, none, { seconds: 20, wiring: { ...START, dark: 0 } });
    expect(best.score).toBeGreaterThan(3.84);
    expect(best.works).toBe(true);
  });
  it('finds the same working wiring on a slow computer', async () => {
    const program = { code: follow, machine: line };
    const normal = await settle(mj, program, none);
    const tick = vi.spyOn(Session.prototype, 'tick');
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => tick.mock.calls.length * 3);
    try {
      const slow = await settle(mj, program, none);
      expect(slow.works).toBe(true);
      expect(slow).toEqual(normal);
      expect(tick.mock.contexts[0].time).toBeLessThan(3); // The first wiring loses the line early.
    } finally { clock.mockRestore(); tick.mockRestore(); }
  });
  it('stops and frees a wiring when cancelled during the run', async () => {
    let cancelled = false;
    const original = Session.prototype.tick;
    const tick = vi.spyOn(Session.prototype, 'tick').mockImplementationOnce(function (until) {
      setTimeout(() => { cancelled = true; }, 0);
      return original.call(this, until);
    });
    const free = vi.spyOn(Session.prototype, 'free');
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => tick.mock.calls.length * 3);
    try {
      await settle(mj, { code: follow, machine: line }, none, { wiring: { ...START, dark: 0 }, gone: () => cancelled });
      expect(cancelled).toBe(true);
      expect(tick.mock.calls.length).toBeLessThan(20);
      expect(free).toHaveBeenCalledOnce();
    } finally { clock.mockRestore(); free.mockRestore(); tick.mockRestore(); }
  });
  it('reports an unfinished timed trial as unknown', async () => {
    let now = 0;
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => now += 3000);
    try {
      const best = await settle(mj, { code: follow, machine: line }, none, { wiring: START });
      expect(best.works).toBeUndefined();
      const html = renderToString(React.createElement(Loose, { machine: line, wiring: START, code: follow, found: { ...best, code: follow } }));
      expect(html).toContain('ran out of time');
    } finally { clock.mockRestore(); }
  });
  it('withdraws a good line score if the sketch crashes before the trial ends', async () => {
    const code = follow.replace('bool l', 'if(millis()>8000){int a[1]; a[2]=1;} bool l');
    const wiring = { ...START, dark: 0 };
    const result = await settle(mj, { code, files: {}, machine: line }, none, { wiring });
    expect(result.tried).toBe(1);
    expect(result.works).toBe(false);
  });
  it('shows the physical sensor strip and the applied wheel duties after swaps', () => {
    const wiring = { ...START, mirror: true, cross: true };
    const s = play({ code: DRIVE + 'void loop(){wheels(255,0);}', machine: line }, { wiring }, .1);
    expect(s.wires.strip().map(e => [e.name, e.pin])).toEqual([['rightSensor', 12], ['middleSensor', 9], ['leftSensor', 8]]);
    expect(s.machine.duty).toEqual([0, 1]);
    s.free();
  });
  it('does not claim a wiring when the program itself is wrong', async () => {
    const best = await settle(mj, { code: `${DRIVE}void loop() { if (digitalRead(8) || digitalRead(12)) wheels(90, 90); else wheels(110, 110); }`, files: {}, machine: line }, none);
    expect(best.works).toBe(false);
  });
  it('says when a robot did not move, instead of praising its wires', async () => {
    const best = await settle(mj, { code: `${DRIVE}void loop() { delay(10); }`, files: {}, machine: { ...line, follows: 'edge' } }, none);
    expect(best.still).toBe(true);
    expect(best.tried).toBe(1);
  });
  it('tells about a pin that was never set up, and about the timer that Servo takes', () => {
    const s = play({ code: '#include <Servo.h>\nServo head;\nvoid setup() { head.attach(12); head.write(20); digitalWrite(2, HIGH); analogWrite(9, 60); }\nvoid loop() {}', machine: { ...base, parts: [...BOTH, { kind: 'servo', name: 'head', pins: { signal: 12 }, file: 'r.ino', line: 1 }] } }, { place: 'empty' }, 0.1);
    expect([...s.wires.told].join()).toMatch(/Pin 2 was never set to OUTPUT/);
    expect([...s.wires.told].join()).toMatch(/Servo library takes the timer/);
    s.free();
  });
  it('stops with the line of a mistake, and switches the motors off', () => {
    const s = play({ code: `${DRIVE}int v[2];\nvoid loop() { wheels(200, 200); delay(100);\n v[5] = 1; }`, machine: { ...base, parts: BOTH } }, { place: 'empty' }, 1);
    expect(s.status).toBe('failed');
    expect(s.error.line).toBe(5);
    s.tick();
    expect(s.machine.duty).toEqual([0, 0]);
    s.free();
  });
  it('stops servos that are wheels when the program breaks', () => {
    const wheel = (side, pin) => ({ kind: 'motor', id: side, name: side, side, how: 'servo', back: false, pins: { signal: pin }, why: 'by its name', file: 'r.ino', line: 1 });
    const s = play({ code: '#include <Servo.h>\nServo l, r;\nvoid setup() { l.attach(9); r.attach(10); }\nvoid loop() { l.write(180); r.write(0); delay(20); int a[1]; a[5] = 2; }', machine: { ...base, parts: [wheel('left', 9), wheel('right', 10)] } }, { place: 'empty' }, 1);
    expect(s.status).toBe('failed');
    for (let i = 0; i < 400; i += 1) s.tick();
    expect(s.machine.duty).toEqual([0, 0]);
    expect(Math.abs(s.machine.now[0])).toBeLessThan(0.02);
    s.free();
  });
  it('drives the same way line by line as in one go', () => {
    const s = play({ code: `${DRIVE}void loop() {\n  wheels(200, 200);\n  delay(800);\n  wheels(0, 0);\n  delay(800);\n}`, machine: { ...base, parts: BOTH } }, { place: 'empty' }, 0.1);
    s.status = 'paused';
    for (let i = 0; i < 60 && s.time < 1.2; i += 1) s.step();
    expect(Math.abs(s.machine.heading)).toBeLessThan(12);
    expect(s.machine.under(0, 0)[0]).toBeGreaterThan(0.2);
    s.free();
  });
  it('pauses and goes on line by line', () => {
    const s = play({ code: `${DRIVE}int n = 0;\nvoid loop() {\n  n++;\n  delay(200);\n}`, machine: { ...base, parts: BOTH } }, { place: 'empty' }, 0.5);
    s.status = 'paused';
    const before = s.sketch.us;
    s.step('void loop(){}');
    expect(s.sketch.us).toBe(before);
    const lines = new Set();
    for (let i = 0; i < 6; i += 1) { s.step(); lines.add(s.sketch.line); }
    expect([...lines]).toEqual(expect.arrayContaining([5, 6]));
    expect(s.time * 1e6).toBeGreaterThan(s.sketch.us - 4000);
    s.free();
  });
});

it('knows which servo is which joint', () => {
  const s = (name) => ({ name });
  expect([...jointsOf([s('gripper'), s('base'), s('elbow')]).values()]).toEqual(['gripper', 'base', 'elbow']);
  expect([...jointsOf([s('servo1'), s('servo2'), s('servo3'), s('servo4')]).entries()].map(([a, j]) => `${a.name} ${j}`).sort()).toEqual(['servo1 base', 'servo2 shoulder', 'servo3 elbow', 'servo4 gripper']);
});
it('tries only what the code leaves open', () => {
  expect(guesses({ ...base, follows: 'line', parts: [...BOTH, eye('left', 8), eye('right', 9)] })).toEqual([{ ...START, dark: 1 }, { ...START, dark: 0 }, { ...START, dark: 1, close: true }, { ...START, dark: 0, close: true }]);
});

it('keeps a continuous servo still at 1500 microseconds', () => {
  const wheel = { ...BOTH[0], how: 'servo', pins: { signal: 9 } };
  const s = play({ machine: { ...base, parts: [wheel] }, code: 'Servo l; void setup(){l.attach(9); l.write(1500);} void loop(){}' }, {}, .1);
  expect(s.machine.duty[0]).toBe(0);
  s.free();
});

it('uses the declared chip for macros, bus pins and output limits', () => {
  const machine = { ...base, parts: [motor('left', 'left', 2, 3, 34)] };
  const code = `void setup(){
#ifdef ARDUINO_AVR_MEGA2560
  Serial.println(SDA); Serial.println(SCL); Serial.println(MOSI); Serial.println(MISO); Serial.println(SCK);
#endif
  pinMode(34,OUTPUT); analogWrite(34,255);
} void loop(){}`;
  const s = play({ machine, code, chip: 'atmega2560' }, {}, .1);
  expect(s.sketch.serial).toBe('20\n21\n51\n50\n52\n');
  s.free();
  for (const chip of ['esp32', 'atmega328p']) {
    const t = play({ machine, code, chip }, {}, .1);
    expect(t.wires.pins[34]).toBeUndefined();
    expect([...t.wires.told].join()).toMatch(chip === 'esp32' ? /Input only/ : /unavailable/);
    t.free();
  }
});

it('keeps one masked button edge and drops pending edges on detach', () => {
  const machine = { form: 'board', parts: [{ kind: 'button', pins: { signal: 2 } }] };
  const code = `int hits=0; void hit(){hits++;}
    void setup(){pinMode(2,INPUT_PULLUP); attachInterrupt(digitalPinToInterrupt(2),hit,FALLING);
      noInterrupts(); delay(100); interrupts(); delay(100); noInterrupts(); delay(100);
      detachInterrupt(digitalPinToInterrupt(2)); interrupts();}
    void loop(){delay(100);}`;
  const s = play({ machine, code }, {}, .01);
  const press = value => { s.wires.levels.set(2, value); s.sketch.advance(10000); };
  press(1); press(0); press(1);
  expect(s.sketch.get('hits')).toBe(0);
  s.sketch.advance(180000);
  expect(s.sketch.get('hits')).toBe(1);
  press(0); press(1); s.sketch.advance(100000);
  press(0); press(1);
  expect(s.sketch.get('hits')).toBe(1);
  s.free();
});

it('lists the skipped library and command with their lines on Run', () => {
  const s = play({ machine: { form: 'board', parts: [] }, code: '#include <Wire.h>\nvoid setup(){\nWire.begin();\n} void loop(){}' }, {}, .01);
  const { program, notes } = s.sketch;
  const html = renderToString(React.createElement(Notices, { notes: [], skipped: [...program.missing, ...notes], files: program.titles }));
  expect(html).toContain('Incomplete simulation');
  expect(html).toContain('Line 1. Wire');
  expect(html).toContain('Line 3. Wire.begin()');
  s.free();
});

it('reads A6 and A7 on the Nano by name and channel', () => {
  const machine = { form: 'board', parts: ['A6', 21].map(signal => ({ kind: 'analog', pins: { signal } })) };
  const s = play({ machine, chip: 'atmega328p', code: 'void setup(){ Serial.println(A6); Serial.println(A7); Serial.println(analogRead(A6)); Serial.println(analogRead(7)); } void loop(){}' }, {}, .01);
  expect(s.sketch.serial).toBe('20\n21\n512\n512\n');
  expect(s.wires.told.size).toBe(0);
  s.free();
});

it('uses the requested resolution unless the project names a classic AVR board', () => {
  const machine = { form: 'board', parts: [{ kind: 'analog', pins: { signal: 'A0' } }] };
  const commands = ['analogReadResolution(12)', 'analogWriteResolution(12)', 'analogWriteFreq(500)'];
  for (const chip of ['', 'esp8266', 'pico', 'zero']) {
    const code = `void setup(){ ${commands.join(';')}; analogWrite(5,1024); Serial.println(analogRead(A0)); } void loop(){}`;
    const s = play({ machine, code, chip }, {}, .01);
    expect(s.error).toBeNull();
    expect(s.sketch.serial).toBe('2048\n');
    expect(s.wires.pins[5].value).toBeCloseTo(.25);
    s.free();
  }
  for (const chip of ['uno', 'nano', 'atmega2560']) for (const command of commands) {
    const s = play({ machine, chip, code: `void setup(){ ${command}; } void loop(){}` }, {}, .01);
    expect(s.error?.message).toMatch(/not supported/);
    s.free();
  }
});

it('locks scene controls until WebGL is ready', () => {
  const show = ready => renderToString(React.createElement(Controls, { ready }, React.createElement('button', null, 'Run')));
  expect(show(false)).toMatch(/<fieldset[^>]* disabled=""/);
  expect(show(true)).not.toContain(' disabled=');
});

it('offers the local sketch before any download', () => {
  const page = renderToString(React.createElement(Run));
  expect(page).toMatch(/Simple line follower.*Swap motor pins 2 and 3.*Works without internet.*Obstacle avoider/s);
});

it('labels a live servo angle with its program name alone', () => {
  const now = { time: 1, motors: [], servos: [90] };
  const servos = [{ kind: 'servo', name: 'servo1' }];
  const page = renderToString(React.createElement(LiveReadings, { now, servos }));
  expect(page).toMatch(/>servo1<\/dt>.*>90</);
});
