import { beforeAll, describe, expect, it } from 'vitest';
import load from '@mujoco/mujoco';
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
  it('finds the wiring that lets a line follower do its job', async () => {
    const program = { code: follow, files: {}, machine: line };
    const best = await settle(mj, program, none);
    expect(best.works).toBe(true);
    expect(best.wiring.dark).toBe(0);
    const s = play(program, { wiring: best.wiring }, 12);
    expect(s.progress().gone).toBeGreaterThan(1.5);
    s.free();
  });
  it('does not claim a wiring when the program itself is wrong', async () => {
    const best = await settle(mj, { code: `${DRIVE}void loop() { if (digitalRead(8) || digitalRead(12)) wheels(90, 90); else wheels(110, 110); }`, files: {}, machine: line }, none);
    expect(best.works).toBe(false);
  });
  it('says when a robot did not move, instead of praising its wires', async () => {
    const best = await settle(mj, { code: `${DRIVE}void loop() { delay(10); }`, files: {}, machine: { ...line, follows: 'edge' } }, none);
    expect(best.still).toBe(true);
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
