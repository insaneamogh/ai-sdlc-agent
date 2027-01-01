/**
 * The other end of the wires: what a sketch switches turns the motors of the simulated robot, and what it reads comes from
 * the simulated sensors. The sketch only ever sees pins, as on the real board.
 */
import { boards, mega, pinConstants, pinIssue } from '../bench/boards';
import { Arm, Rover } from '../robots/machines';
import { COURSES, RING } from '../robots/models';

const DEG = 180 / Math.PI;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const DROP = 0.8; // what is left of the battery's volts behind an L298N

/** The rover without its own speed control: the program has the motors in its hands. */
export class WiredRover extends Rover {
  constructor(world, options) { super(world, options); this.duty = [0, 0]; this.real = [0, 0]; this.head = 0; }

  tick() {
    const { w } = this;
    if (w.time < this.next) return;
    const dt = 0.002;
    this.next = w.time + dt - 1e-9;
    this.heading += w.sensor('gyro')[2] * DEG * dt;
    [0, 1].forEach((i) => {
      const angle = w.angle(this.sides[i][0]);
      this.now[i] += (((angle - this.last[i]) / dt) * this.radius - this.now[i]) * 0.08;
      this.last[i] = angle;
      this.real[i] += (this.duty[i] - this.real[i]) * 0.06; // the coil and the play in the gears take the edge off a start
      this.used[i] = this.real[i] * this.volts * DROP;
      this.sides[i].forEach((name) => w.control(name, this.used[i]));
    });
  }

  /** Distance in a direction, 0 ahead and 90 to the left. Null when nothing is in reach. */
  look(turn, reach = 4) {
    const { w } = this;
    const from = w.site('front');
    const m = w.turned('robot');
    const near = Math.min(...[-9, -4.5, 0, 4.5, 9].map((a) => { const r = (turn + a) / DEG; const [c, s] = [Math.cos(r), Math.sin(r)]; return w.ray(from, [m[0] * c + m[1] * s, m[3] * c + m[4] * s, m[6] * c + m[7] * s], w.id('body', 'robot')); }));
    return near > reach ? null : Math.max(0.02, near);
  }

  /** The place on the floor under a sensor: metres ahead of the middle, and to the left. */
  under(ahead, left) { const c = this.w.body('robot'); const m = this.w.turned('robot'); return [c[0] + m[0] * ahead + m[1] * left, c[1] + m[3] * ahead + m[4] * left]; }
}

/** How dark the floor is at a point, 0 to 1. */
export function darkness(place, [x, y]) {
  if (place === 'ring') { const r = Math.hypot(x, y); return clamp((RING - 0.04 - r) / 0.006 + 0.5, 0, 1); }
  const line = COURSES[place];
  if (!line) return 0;
  for (let i = 1; i < line.length; i += 1) { // most pieces are far away, and this runs thousands of times a second
    const [p, q] = [line[i - 1], line[i]];
    if (x < Math.min(p[0], q[0]) - 0.017 || x > Math.max(p[0], q[0]) + 0.017 || y < Math.min(p[1], q[1]) - 0.017 || y > Math.max(p[1], q[1]) + 0.017) continue;
    return clamp((0.013 - along(line, x, y)[0]) / 0.006, 0, 1);
  }
  return 0;
}
/** [distance to the line, how far along it] */
export function along(line, x, y) {
  let best = [Infinity, 0];
  let gone = 0;
  for (let i = 1; i < line.length; i += 1) {
    const [p, q] = [line[i - 1], line[i]];
    const d = [q[0] - p[0], q[1] - p[1]];
    const long = Math.hypot(...d);
    const t = clamp(((x - p[0]) * d[0] + (y - p[1]) * d[1]) / (long * long || 1), 0, 1);
    const far = Math.hypot(p[0] + t * d[0] - x, p[1] + t * d[1] - y);
    if (far < best[0]) best = [far, gone + t * long];
    gone += long;
  }
  return [...best, gone];
}

const JOINTS = [['base', /base|bottom|waist|body|turn/i], ['shoulder', /should|arm1|lower/i], ['elbow', /elbow|fore|arm2|upper/i], ['wrist', /wrist|pitch/i], ['roll', /roll|rot|twist/i], ['gripper', /grip|claw|hand|jaw|clamp|finger/i]];
/** Which servo moves which joint: by name where names say it, the rest in order. */
export function jointsOf(servos) {
  const out = new Map();
  const free = new Set(JOINTS.map(([j]) => j));
  servos.forEach((s) => { const j = JOINTS.find(([n, words]) => free.has(n) && words.test(s.name)); if (j) { out.set(s, j[0]); free.delete(j[0]); } });
  if (servos.length > 3 && !out.size) { out.set(servos[servos.length - 1], 'gripper'); free.delete('gripper'); }
  servos.forEach((s) => { if (!out.has(s) && free.size) { const [j] = free; out.set(s, j); free.delete(j); } });
  return out;
}

export class WiredArm extends Arm {
  constructor(world, options) { super(world, options); this.rate = 260; }

  /** A hobby servo at 90 stands in the middle of its joint. */
  point(joint, angle) {
    const p = this.parts.find((x) => x.name === joint);
    const middle = { base: 0, shoulder: 90, elbow: 70, wrist: 40, roll: 0, gripper: 30 }[joint];
    this.goal[joint] = clamp(joint === 'gripper' ? p.from + ((p.to - p.from) * angle) / 180 : middle + (joint === 'shoulder' ? 90 - angle : angle - 90), p.from, p.to);
  }
}

export const START = { dark: 1, mirror: false, cross: false, flip: {}, near: 0, close: false }; // close: two sensors that both sit on the line

/** Which board: the one the project names, or a Mega when the pins do not exist on an Uno. */
export function boardOf(machine, chip = '', code = '') {
  if (/^esp|rp2040/i.test(chip) || (!chip && /#\s*include\s*<(WiFi|ESP\w*|esp_\w+|BluetoothSerial|ESP32Servo|WebServer|BLE\w*)\.h>|\bledc(Setup|Attach|Write)|\bGPIO_NUM_|\bIRAM_ATTR/.test(code))) return boards.esp32;
  const all = machine.parts.flatMap((p) => Object.values(p.pins));
  if (chip) return /mega2560|^mega$/i.test(chip) ? mega : boards.uno;
  return all.some((p) => typeof p === 'number' && p > 21) ? mega : boards.uno;
}

export class Wires {
  /** machine: what the server found out about the program. robot: WiredRover, WiredArm or null. */
  constructor(machine, robot, { place = 'empty', wiring = START, board = boards.uno } = {}) {
    Object.assign(this, { machine, robot, place, wiring, model: board, pins: {}, parts: [], memory: {}, readings: {}, faults: [], levels: new Map(), ports: new Map(), told: new Set() });
    // The Nano shares the Uno core but exposes two more ADC channels.
    if (board === boards.uno) this.model = { ...board, analog: [...board.analog, 20, 21] };
    this.constants = pinConstants(this.model);
    this.connected = () => false;
    this.clock = () => 0;
    this.at = new Map(); // pin -> what hangs there
    const hang = (pin, thing) => { const n = this.number(pin); if (n !== null) this.at.set(n, thing); };
    const of = (kind) => machine.parts.filter((p) => p.kind === kind);
    this.motors = of('motor').map((m) => ({ ...m, a: this.number(m.pins.a), b: this.number(m.pins.b), speed: this.number(m.pins.speed), brake: this.number(m.pins.brake) }));
    this.sonars = of('sonar').map((s) => { const it = { ...s, trig: this.number(s.pins.trig), echo: this.number(s.pins.echo), start: -1, end: -1, high: null, seen: null }; hang(s.pins.trig, { sonar: it, end: 'trig' }); hang(s.pins.echo, { sonar: it, end: 'echo' }); return it; });
    const eyes = of('eye');
    const step = eyes.length === 2 ? (wiring.close ? 0.013 : 0.036) : eyes.length === 3 ? 0.02 : eyes.length <= 5 ? 0.0145 : 0.0095;
    this.eyes = eyes.map((e, i) => { const it = { ...e, left: ((eyes.length - 1) / 2 - i) * step, turn: { left: 35, right: -35 }[e.side] || 0, seen: 0 }; hang(e.pins.signal, { eye: it }); return it; });
    this.servos = of('servo').map((s) => ({ ...s, pin: this.number(s.pins.signal) }));
    this.joints = robot instanceof WiredArm ? jointsOf(this.servos) : new Map();
    this.controls = machine.parts.filter((p) => ['button', 'joystick', 'knob', 'light', 'soil', 'water', 'flame', 'gas', 'motion', 'battery', 'temperature', 'analog', 'input'].includes(p.kind)).map((p) => ({ ...p, pin: this.number(p.pins.signal) }));
    this.controls.forEach((c) => { this.levels.set(c.pin, c.kind === 'button' ? null : ['joystick', 'knob', 'analog', 'battery', 'light', 'soil'].includes(c.kind) ? 0.5 : 0); hang(c.pins.signal, { control: c }); });
  }

  number(pin) {
    if (pin === undefined || pin === null || pin === '') return null;
    if (typeof pin === 'number') return pin;
    if (Object.hasOwn(this.constants, pin)) return this.constants[pin];
    return /^\d+$/.test(pin) ? Number(pin) : null;
  }

  // ---- what the sketch calls
  warn(text) { this.told.add(text); }

  invalid(n, use) {
    const issue = pinIssue(this.model, n, use);
    if (issue) this.warn('Pin ' + n + '. ' + issue);
    return !!issue;
  }

  mode(n, mode) {
    if (this.invalid(n, mode)) return;
    this.pins[n] = { mode, value: this.pins[n]?.mode === 'output' && mode === 'output' ? this.pins[n].value : 0 };
  }

  input(n) { if (!this.pins[n] || this.pins[n].mode === 'output') this.mode(n, 'input'); }

  write(n, value, pwm = false) {
    if (this.invalid(n, 'output')) return;
    if (pwm && this.model.pwm && !this.model.pwm.includes(n)) { this.warn(`Pin ${n} cannot give in-between values on an ${this.model.name}: it is only on or off.`); value = +(value >= 0.5); }
    if (pwm && this.model.chip === boards.uno.chip && [9, 10].includes(n) && this.servos.some((s) => this.pins[s.pin]?.servo !== undefined)) { this.warn(`The Servo library takes the timer of pins 9 and 10, so analogWrite(${n}) only switches on and off here, as on a real Uno.`); value = +(value >= 0.5); }
    const pin = this.pins[n];
    if (!pwm && pin?.mode !== 'output') { if (this.motors.some((m) => [m.a, m.b, m.speed].includes(n))) this.warn(`Pin ${n} was never set to OUTPUT, so it gives almost no current.`); this.pins[n] = { mode: value ? 'pullup' : 'input', value: 0 }; return; }
    this.pins[n] = { mode: 'output', value: clamp(value, 0, 1) };
    const thing = this.at.get(n);
    if (thing?.end === 'trig') this.trigger(thing.sonar, value >= 0.5);
  }

  port(n, duty) { this.ports.set(n, duty); }

  /** The sensor listens for a pulse of 10 µs and answers with one that lasts as long as the sound was under way. */
  trigger(s, on) {
    const now = this.clock();
    if (on) { s.high ??= now; return; }
    if (s.high === null || now - s.high < 8) { s.high = null; return; }
    s.high = null;
    const far = this.robot?.look ? this.robot.look(this.facing(s)) : s.set ?? 0.6;
    s.seen = far;
    s.start = now + 450;
    s.end = s.start + (far === null ? 38000 : Math.round((far * 2e6) / 343));
  }

  facing(s) {
    if (s.side === 'left') return 90;
    if (s.side === 'right') return -90;
    if (s.side !== 'turned') return 0;
    const angle = this.pins[this.servos[0]?.pin]?.servo;
    return angle === undefined ? 0 : angle - 90;
  }

  next(us) { return Math.min(...this.sonars.flatMap((s) => [s.start, s.end]).filter((t) => t > us), Infinity); }

  step() {}

  dark(n) { const eye = this.at.get(this.model.avr && n < this.model.analog.length ? this.model.analog[0] + n : n)?.eye; return eye ? this.see(eye) : 0; }

  strip() {
    return (this.wiring.mirror ? [...this.eyes].reverse() : this.eyes)
      .map(e => ({ name: e.name, pin: e.pins.signal, seen: e.seen }));
  }

  see(eye) {
    if (!this.robot?.under) return 0;
    // The floor cannot change between physics steps.
    if (eye.time === this.robot.w.time) return eye.seen;
    eye.time = this.robot.w.time;
    eye.seen = darkness(this.place, this.robot.under(0.1, this.wiring.mirror ? -eye.left : eye.left));
    return eye.seen;
  }

  read(n, analog = false, bits = this.model.adc) {
    if (analog && this.model.avr && n < this.model.analog.length) n += this.model.analog[0];
    if (analog && this.model.analog.includes(n) && !this.model.pins.includes(n)) {
      this.pins[n] ||= { mode: 'input', value: 0 };
    } else if (this.invalid(n, analog ? 'adc' : 'input')) return 0;
    if (!this.pins[n]) this.mode(n, 'input');
    const most = 2 ** bits - 1;
    const thing = this.at.get(n);
    if (thing?.end === 'echo') { const now = this.clock(); return +(now >= thing.sonar.start && now < thing.sonar.end); }
    if (thing?.eye) {
      this.sawFloor = true;
      if (this.machine.follows === 'things') {
        const far = this.robot?.look?.(thing.eye.turn, 0.8) ?? null;
        thing.eye.seen = far !== null && far < 0.22 ? 1 : 0;
        return analog ? Math.round(most * (far === null ? 0.08 : clamp(0.09 / far, 0.08, 0.95))) : thing.eye.seen ? this.wiring.near : 1 - this.wiring.near;
      }
      const dark = this.see(thing.eye);
      if (analog) return Math.round(most * (0.06 + 0.82 * (this.wiring.dark ? dark : 1 - dark)));
      return dark > 0.5 ? this.wiring.dark : 1 - this.wiring.dark;
    }
    const pull = this.pins[n].mode === 'pullup';
    if (thing?.control) {
      const set = this.levels.get(n);
      if (thing.control.kind === 'button') return set ? (pull ? 0 : 1) * (analog ? most : 1) : (pull ? 1 : 0) * (analog ? most : 1);
      return analog ? Math.round(most * (set ?? 0)) : +(set >= 0.5);
    }
    if (this.pins[n].mode === 'output') return +(this.pins[n].value >= 0.5);
    return analog ? 0 : +pull;
  }

  // ---- what the wires do to the robot
  /** -1 to 1 for one motor. */
  duty(m) {
    const at = (n) => (n === null ? 0 : this.pins[n]?.mode === 'output' ? this.pins[n].value : 0);
    let v;
    if (m.how === 'servo') { const pulse = this.pins[this.number(m.pins.signal)]?.pulse; const off = pulse === undefined ? 0 : clamp((pulse - 1500) / 900, -1, 1); v = Math.abs(off) < 0.045 ? 0 : (m.side === 'right' ? -off : off) * 0.45; } else if (m.how === 'port') v = this.ports.get(Number(m.pins.port)) || 0;
    else if (m.brake !== null && at(m.brake) > 0.5) v = 0;
    else if (m.how === 'speed') v = at(m.speed);
    else if (m.how === 'direction') v = (at(m.a) > 0.5 === !m.back ? 1 : -1) * at(m.speed);
    else v = (at(m.a) - at(m.b)) * (m.speed === null ? 1 : at(m.speed));
    return this.wiring.flip[m.id] ? -v : v;
  }

  apply() {
    if (this.robot instanceof WiredRover) {
      const sides = { left: [], right: [] };
      this.motors.forEach((m) => { sides[m.side]?.push(this.duty(m)); });
      this.drove ||= sides.left.some(Boolean) || sides.right.some(Boolean);
      const mean = (list) => (list.length ? list.reduce((a, b) => a + b, 0) / list.length : 0);
      const both = [mean(sides.left), mean(sides.right)];
      this.robot.duty = this.wiring.cross ? both.reverse() : both;
      const turned = this.sonars.find((s) => s.side === 'turned');
      this.robot.head = turned ? this.facing(turned) : 0;
    }
    this.joints.forEach((joint, s) => { const angle = this.pins[s.pin]?.servo; if (angle !== undefined) this.robot.point(joint, angle); });
  }
}
