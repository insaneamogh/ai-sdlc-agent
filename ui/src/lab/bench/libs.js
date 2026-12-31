/**
 * The Arduino libraries this lab has, in the behaviour their programs count on. Each acts on the simulated pins,
 * so a distance sensor behind NewPing sees the same wall as one that is read by hand.
 */
import { fail } from './cpp';

const SCREEN = { LiquidCrystal: 1, LiquidCrystal_I2C: 1 };
export const CONSTANTS = {
  FORWARD: 1, BACKWARD: 2, BRAKE: 3, RELEASE: 4, MOTOR12_64KHZ: 1, MOTOR12_8KHZ: 2, MOTOR12_2KHZ: 3, MOTOR12_1KHZ: 4, MOTOR34_64KHZ: 1, MOTOR34_8KHZ: 2, MOTOR34_1KHZ: 3,
  US_ROUNDTRIP_CM: 57, US_ROUNDTRIP_IN: 146, NO_ECHO: 0, CM: 1, INC: 2, DHT11: 11, DHT22: 22, DHT21: 21,
  MANUAL: 0, AUTOMATIC: 1, DIRECT: 0, REVERSE: 1, P_ON_M: 0, P_ON_E: 1, QTR_EMITTERS_OFF: 0, QTR_EMITTERS_ON: 1, QTR_NO_EMITTER_PIN: 255, BUTTON_PULLUP: 1, BUTTON_PULLUP_INTERNAL: 2, BUTTON_PULLDOWN: 0,
};

export function libraries(rt, { val, cast, text }) {
  const { circuit } = rt;
  const uint = (x) => val(Math.max(0, Math.round(x)), 'unsigned long');
  const numbers = (cell) => (Array.isArray(cell?.v) ? cell.v : cell?.v?.a ? cell.v.a.slice(cell.v.i) : []);
  const put = (cell, v) => { if (cell) cell.v = cast(v, cell.t).v; };

  function make(type, args) {
    const a = args.map((x) => x.v);
    const o = { lib: type };
    if (type === 'Servo') Object.assign(o, { angle: 90 });
    else if (type === 'NewPing') Object.assign(o, { trig: a[0], echo: a[1], most: a[2] ?? 500 });
    else if (['Ultrasonic', 'HCSR04', 'UltraSonicDistanceSensor'].includes(type)) Object.assign(o, { trig: a[0], echo: a[1] ?? a[0], most: 400 });
    else if (type === 'AF_DCMotor') Object.assign(o, { port: a[0], speed: 0, way: 0 });
    else if (type in SCREEN) { const [w, h] = type === 'LiquidCrystal' ? [16, 2] : [a[1] ?? 16, a[2] ?? 2]; Object.assign(o, screen(w, h)); rt.screens.push(o); if (rt.screens.length > 4) rt.screens.shift(); } else if (type === 'PID') Object.assign(o, { input: args[0]?.v?.a?.[0], output: args[1]?.v?.a?.[0], aim: args[2]?.v?.a?.[0], k: [a[3], a[4], a[5]], sign: a[a.length - 1] === 1 && args.length >= 7 ? -1 : 1, from: 0, to: 255, on: false, every: 100, last: -1e9, sum: 0, before: 0 });
    else if (type === 'Button' || type === 'ezButton') { Object.assign(o, { pin: a[0], low: type === 'ezButton' || a[1] !== 0, was: false }); circuit.mode(a[0], 'pullup'); } else if (type.startsWith('QTR')) { o.pins = numbers(args[0]).map((c) => c.v); o.old = o.pins.length > 0; if (a[1] < o.pins.length) o.pins.length = a[1]; }
    return o;
  }
  const size = (n, most) => Math.min(most, Math.max(1, Math.trunc(n) || 1)); // the largest of these displays has 40 x 4
  const screen = (w, h) => sized(size(w, 40), size(h, 4));
  const sized = (w, h) => ({ w, h, rows: Array.from({ length: h }, () => ' '.repeat(w)), x: 0, y: 0 });

  function* ping(o, line) {
    yield* rt.builtin('pinMode', [val(o.trig), val(1)], line);
    yield* rt.builtin('digitalWrite', [val(o.trig), val(0)], line);
    yield { line, wait: 4 };
    yield* rt.builtin('digitalWrite', [val(o.trig), val(1)], line);
    yield { line, wait: 10 };
    yield* rt.builtin('digitalWrite', [val(o.trig), val(0)], line);
    if (circuit.input) circuit.input(o.echo); else yield* rt.builtin('pinMode', [val(o.echo), val(0)], line);
    return (yield* rt.builtin('pulseIn', [val(o.echo), val(1), val(Math.round(o.most * 57 + 500))], line)).v;
  }
  const drive = (o) => circuit.port?.(o.port, o.way * o.speed);

  function* eyes(o, line) { // 0 for bright to 1000 for dark, and the usual weighted place of the line
    const seen = [];
    for (const pin of o.pins || []) seen.push(circuit.dark ? circuit.dark(pin) * 1000 : (yield* rt.builtin('analogRead', [val(pin)], line)).v / 1.023);
    yield { line, wait: 250 * (seen.length || 1) };
    return seen;
  }

  /** One method of a library object. */
  function* call(o, name, args, line) {
    const a = args.map((x) => x.v);
    const type = o.lib;
    if (type === 'Servo') { if (['attached', 'writeMicroseconds'].includes(name)) { if (name === 'attached') return val(+(o.pin !== undefined)); return yield* rt.builtin('Servo.write', [val(a[0] > 200 ? ((a[0] - 544) * 180) / (2400 - 544) : a[0])], line, o); } return yield* rt.builtin(`Servo.${name}`, args, line, o); }
    if (['NewPing', 'Ultrasonic', 'HCSR04', 'UltraSonicDistanceSensor'].includes(type)) {
      if (name === 'convert_cm') return uint(Math.floor(a[0] / 57));
      if (name === 'convert_in') return uint(Math.floor(a[0] / 146));
      if (name === 'ping_median') { const all = []; for (let i = 0; i < (a[0] || 5); i += 1) { all.push(yield* ping(o, line)); yield { line, wait: 29000 }; } const good = all.filter(Boolean).sort((x, y) => x - y); return uint(good[good.length >> 1] || 0); }
      const us = yield* ping(o, line);
      if (['ping', 'timing', 'Timing'].includes(name)) return uint(us);
      if (name === 'ping_in') return uint(Math.floor(us / 146));
      if (['ping_cm', 'read', 'distanceRead', 'Ranging', 'getDistance', 'dist'].includes(name)) return uint(Math.floor(us / 57));
      if (name === 'measureDistanceCm') return val(us ? us / 58 : -1, 'double');
    }
    if (type === 'AF_DCMotor') {
      if (name === 'run') { o.way = { 1: 1, 2: -1 }[a[0]] || 0; drive(o); return val(0); }
      if (name === 'setSpeed') { o.speed = (cast(a[0], 'byte').v) / 255; drive(o); return val(0); }
    }
    if (type in SCREEN) {
      if (name === 'begin' && type === 'LiquidCrystal' && a.length > 1) Object.assign(o, screen(a[0], a[1]));
      else if (name === 'clear') Object.assign(o, screen(o.w, o.h));
      else if (name === 'home') { o.x = 0; o.y = 0; } else if (name === 'setCursor') { [o.x, o.y] = [size(a[0] + 1, 80) - 1, size(a[1] + 1, o.h) - 1]; } else if (name === 'print' || name === 'write') {
        const s = name === 'write' && typeof a[0] === 'number' ? (a[0] < 8 ? '■' : String.fromCharCode(a[0])) : text(args[0], args[1]?.v);
        if (o.x < o.w) { const row = o.rows[o.y].slice(0, o.x) + s + o.rows[o.y].slice(o.x + s.length); o.rows[o.y] = row.slice(0, o.w).padEnd(o.w); }
        o.x += s.length;
      }
      return val(0);
    }
    if (type === 'SoftwareSerial' || type === 'BluetoothSerial') { if (name === 'begin') { rt.radio = true; return val(1); } if (['listen', 'isListening', 'connected', 'hasClient'].includes(name)) return val(1); return yield* rt.builtin(`Serial.${name}`, args, line); }
    if (type === 'Button' || type === 'ezButton') {
      const down = (circuit.read(o.pin) === 0) === o.low;
      if (name === 'loop') { o.edge = down === o.was ? '' : down ? 'pressed' : 'released'; o.was = down; return val(0); }
      if (type === 'ezButton') { if (name === 'isPressed' || name === 'isReleased') return val(+(o.edge === (name === 'isPressed' ? 'pressed' : 'released'))); if (name.startsWith('getState')) return val(down ? 0 : 1); return val(0); }
      if (name === 'isPressed') return val(+down);
      if (['pressed', 'wasPressed', 'uniquePress', 'stateChanged', 'released', 'toggled'].includes(name)) { const news = down !== o.was; o.was = down; return val(+(news && (name === 'stateChanged' || name === 'toggled' || (name === 'released') !== down))); }
      return val(0);
    }
    if (type === 'DHT') { if (name === 'begin') return val(0); if (name.startsWith('read')) { yield { line, wait: 20000 }; const t = rt.weather?.t ?? 22.5; return val(name === 'readHumidity' ? rt.weather?.h ?? 45 : a[0] ? t * 1.8 + 32 : t, 'float'); } if (name === 'computeHeatIndex') return val(a[0], 'float'); }
    if (type === 'PID') {
      if (name === 'Compute') {
        const now = rt.us / 1000;
        if (!o.on || now - o.last < o.every) return val(0, 'bool');
        const dt = o.every / 1000;
        const off = (o.aim.v - o.input.v);
        const clip = (x) => Math.min(o.to, Math.max(o.from, x));
        o.sum = clip(o.sum + o.sign * o.k[1] * dt * off);
        const out = o.sign * o.k[0] * off + o.sum - (o.sign * o.k[2] * (o.input.v - o.before)) / dt;
        o.before = o.input.v; o.last = now;
        put(o.output, clip(out));
        return val(1, 'bool');
      }
      if (name === 'SetMode') { if (a[0] && !o.on) { o.sum = Math.min(o.to, Math.max(o.from, o.output?.v || 0)); o.before = o.input?.v || 0; } o.on = !!a[0]; return val(0); }
      if (name === 'SetOutputLimits') { [o.from, o.to] = a; return val(0); }
      if (name === 'SetSampleTime') { o.every = a[0]; return val(0); }
      if (name === 'SetTunings') { o.k = a.slice(0, 3); return val(0); }
      if (name === 'SetControllerDirection') { o.sign = a[0] ? -1 : 1; return val(0); }
      if (/^GetK[pid]$/.test(name)) return val(o.k['pid'.indexOf(name[4])], 'double');
    }
    if (type.startsWith('QTR')) {
      if (name === 'setSensorPins') { o.pins = numbers(args[0]).map((c) => c.v).slice(0, a[1] ?? 99); return val(0); }
      if (['calibrate', 'read', 'readCalibrated', 'readLine', 'readLineBlack', 'readLineWhite'].includes(name)) {
        const white = name === 'readLineWhite' || (name === 'readLine' && !!a[2]);
        const seen = (yield* eyes(o, line)).map((x) => (white ? 1000 - x : x));
        const into = numbers(args[0]);
        if (name !== 'calibrate') seen.forEach((v, i) => put(into[i], white && name === 'readLine' ? 1000 - v : v));
        if (!name.startsWith('readLine')) return val(0);
        const total = seen.reduce((s, v) => s + (v > 50 ? v : 0), 0);
        if (seen.some((v) => v > 200)) o.at = seen.reduce((s, v, i) => s + (v > 50 ? v * i * 1000 : 0), 0) / total;
        else o.at = (o.at ?? 0) < ((seen.length - 1) * 1000) / 2 ? 0 : (seen.length - 1) * 1000;
        return uint(o.at);
      }
      if (/^(set|emitters|reset)/.test(name)) return val(0);
    }
    if (o.lib === '?') { rt.note(`${o.type}.${name}() does nothing here: this lab does not have that library.`, line); return val(0); }
    return fail(line, `${type} has no method named ${name} in this lab.`);
  }
  return { make, call };
}
