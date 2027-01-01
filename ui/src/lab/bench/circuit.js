import { boards, pinIssue, pinName } from './boards';

export const catalog = {
  led: ['Red LED', 'anode cathode'], resistor: ['Resistor', 'a b', { ohms: 220 }],
  button: ['Push button', 'a b', { pressed: false }], pot: ['Potentiometer', 'V wiper GND', { position: .5 }],
  ldr: ['Light sensor', 'a b', { lux: 100 }], buzzer: ['Buzzer', '+ -'],
  sonar: ['HC-SR04', 'V trig echo GND', { distance: .6 }], servo: ['Servo', 'V signal GND'],
  motor: ['DC motor', '+ -', { locked: false }], bridge: ['H-bridge', 'V IN1 IN2 OUT1 OUT2 GND'],
  supply: ['Power supply', '+ -', { volts: 5 }], capacitor: ['Capacitor', '+ -', { farads: .0001 }],
  diode: ['Diode', 'anode cathode'],
};
export const terminals = type => catalog[type][1].split(' ');
export const part = (type, id = type, settings) => ({ type, id, ...catalog[type][2], ...settings });
export const boardPins = board => ['V', 'GND', ...board.pins.map(String)];
export const endpoint = (board, key) => {
  const pin = key.slice(6);
  return key.startsWith('board.') ? (pin === 'V' ? board.volts + ' V' : pin === 'GND' ? pin : 'Pin ' + pinName(board, +pin)) : key.replace('.', ' · ');
};

// Partial pivoting. Every net has a 1 pS leakage to ground to regularize isolated islands.
function eliminate(rows) {
  for (let i = 0; i < rows.length; i++) {
    let pivot = i;
    for (let j = i + 1; j < rows.length; j++) if (Math.abs(rows[j][i]) > Math.abs(rows[pivot][i])) pivot = j;
    [rows[i], rows[pivot]] = [rows[pivot], rows[i]];
    const r = rows[i];
    for (let j = 0; j < rows.length; j++) {
      if (j === i || !rows[j][i]) continue;
      const f = rows[j][i] / r[i];
      for (let k = i; k <= rows.length; k++) rows[j][k] -= f * r[k];
    }
  }
  return rows.map((r, i) => r[rows.length] / r[i]);
}

// MNA branch convention: current from a to b, V(a)-V(b) = E + R I.
function solve(edges, size) {
  const n = size + edges.filter(e => e.source).length;
  const seen = new Set();
  for (let iter = 0; iter < 4 * n + 24; iter++) {
    const state = edges.map(e => e.diode ? +e.on : e.clamp).join(',');
    if (seen.has(state)) return;
    seen.add(state);
    const m = Array.from({ length: n }, () => new Float64Array(n + 1));
    for (let i = 0; i < size; i++) m[i][i] = 1e-12;
    let k = size;
    for (const e of edges) {
      const { a, b, r, v, source, limit, clamp } = e;
      if (source) {
        e.index = k;
        m[a][k]++; m[b][k]--;
        if (clamp) {
          m[k][k] = 1;
          m[k][n] = clamp * limit;
        } else {
          m[k][a]++; m[k][b]--;
          m[k][k] = -r;
          m[k][n] = v;
        }
        k++;
      } else {
        const g = e.diode && !e.on ? 0 : 1 / r;
        m[a][a] += g; m[b][b] += g;
        m[a][b] -= g; m[b][a] -= g;
        m[a][n] += v * g; m[b][n] -= v * g;
      }
    }
    m[0].fill(0); m[0][0] = 1;
    const x = eliminate(m);
    if (!x.every(Number.isFinite)) return;
    // Switch only the branch furthest outside its valid voltage range.
    let change, worst = 1e-10;
    for (const e of edges) {
      const drop = x[e.a] - x[e.b] - e.v;
      e.i = e.source ? x[e.index] : e.diode && !e.on ? 0 : drop / e.r;
      if (!Number.isFinite(e.i)) return;
      if (e.diode) {
        const error = e.on ? -drop : drop;
        if (error > worst) { worst = error; change = () => { e.on = !e.on; }; }
      } else if (e.limit) {
        const knee = e.limit * e.r;
        const error = e.clamp ? knee - e.clamp * drop : Math.abs(drop) - knee;
        if (error > worst) { worst = error; change = () => { e.clamp = e.clamp ? 0 : Math.sign(drop); }; }
      }
    }
    if (!change) return x;
    change();
  }
}

export function createCircuit({ board = 'uno', parts = [], wires = [], burnt = [] } = {}) {
  parts = [...parts];
  const model = boards[board];
  const memory = Object.fromEntries(parts.map(p => [p.id, { speed: 0, angle: 0, chargeV: 0, dead: burnt.includes(p.id) }]));
  const parent = new Map();
  const find = p => parent.has(p) ? find(parent.get(p)) : p;
  const tree = [];
  wires.forEach(([a, b], i) => {
    if (find(a) === find(b)) return;
    parent.set(find(a), find(b));
    tree.push([a, b, i]);
  });
  // KCL on a spanning forest. Redundant ideal jumpers carry zero by convention.
  const adj = new Map();
  for (const [a, b, i] of tree) for (const [u, v, sign] of [[a, b, 1], [b, a, -1]]) {
    if (!adj.has(u)) adj.set(u, []);
    adj.get(u).push([v, i, sign]);
  }
  const nets = new Map();
  function net(p) {
    const root = find(p);
    if (!nets.has(root)) nets.set(root, nets.size);
    return nets.get(root);
  }
  const ground = net('board.GND');
  const rail = net('board.V');
  const connected = (a, b) => find(a) === find(b);
  const pins = {};
  const history = new Map();
  let elapsed = 0;
  const warnings = new Set();
  const warn = message => warnings.add(message);
  const cpu = {
    model, parts, wires, pins, memory, connected, warnings, warn,
    mode(n, mode) {
      const issue = pinIssue(model, n, mode);
      if (issue) return warn('Pin ' + n + '. ' + issue);
      pins[n] = { mode, value: 0 };
    },
    write(n, value, pwm = false) {
      const issue = pinIssue(model, n, pwm ? 'pwm' : 'output');
      if (issue) {
        warn('Pin ' + n + '. ' + issue);
        if (pinIssue(model, n, 'output')) return;
        value = +(value >= .5);
      }
      if (!pwm && pins[n]?.mode !== 'output') return cpu.mode(n, value ? 'pullup' : 'input');
      pins[n] = { mode: 'output', value: Math.min(1, Math.max(0, value)) };
    },
    read(n, analog = false, bits = model.adc) {
      if (analog && model.avr && n < model.analog.length) n += model.analog[0];
      const issue = pinIssue(model, n, analog ? 'adc' : 'input');
      if (issue) { warn('Pin ' + n + '. ' + issue); return 0; }
      if (!pins[n]) cpu.mode(n, 'input');
      const ratio = cpu.voltage['board.' + n] / model.volts || 0;
      return analog ? Math.round(Math.max(0, Math.min(1, ratio)) * (2 ** bits - 1)) : +(ratio >= .5);
    },
    step(dt = 0) {
      const faults = new Set(warnings);
      elapsed += dt * 1e6;
      const active = new Set();
      function record(key, message, value, unit) {
        active.add(key);
        if (!history.has(key) || value > history.get(key).value)
          history.set(key, { message, value, unit, time: cpu.clock?.() ?? elapsed });
      }
      function report() {
        for (const [key, f] of history) {
          faults.add((active.has(key) ? '' : 'Past fault. ') + f.message + ' Peak ' + +f.value.toFixed(3) + ' ' + f.unit + ' at ' + Math.round(f.time) + ' µs.');
        }
        return [...faults];
      }
      let failed = false;
      const duties = [...new Set(Object.values(pins).map(p => p.value).filter(x => x > 0 && x < 1)), 1].sort((a, b) => a - b);
      const readings = {}, voltage = {}, current = {}, flows = wires.map(() => 0);
      let prev = 0;
      // Piecewise PWM phases preserve the diode threshold and peak overloads.
      for (const duty of duties) {
        const weight = duty - prev;
        prev = duty;
        const edges = [];
        const add = (from, to, r, v = 0, opts) => edges.push({ from, to, a: net(from), b: net(to), r, v, ...opts });
        const source = { source: true };
        add('board.V', 'board.GND', .1, model.volts, source);
        const points = new Set(['board.V', 'board.GND', ...wires.flat()]);
        for (const [n, pin] of Object.entries(pins)) {
          const key = 'board.' + n;
          points.add(key);
          if (pin.mode === 'output') add(key, 'board.GND', 25, pin.value >= duty ? model.volts : 0, { source: true, limit: model.limit, clamp: 0, pin: n });
          if (pin.mode === 'pullup') add(key, 'board.V', 30000);
        }
        for (const p of parts) {
          const { type, id } = p, state = memory[id];
          const keys = terminals(type).map(t => id + '.' + t);
          keys.forEach(k => points.add(k));
          const [a, b, c] = keys, last = keys.at(-1);
          const pair = (r, v, opts) => add(a, last, r, v, opts);
          switch (type) {
            case 'resistor': pair(p.ohms); break;
            case 'button': if (p.pressed) pair(.05); break;
            case 'pot': add(a, b, Math.max(.01, 10000 * (1 - p.position))); add(b, c, Math.max(.01, 10000 * p.position)); break;
            case 'ldr': pair(10000 * (10 / Math.max(.1, p.lux)) ** .7); break;
            case 'led': case 'diode':
              if (!state.dead) pair(type === 'led' ? 5 : 1, type === 'led' ? 1.9 : .65, { diode: id, on: false });
              break;
            case 'capacitor': pair(Math.max(dt, 1e-9) / p.farads, state.chargeV); break;
            case 'motor':
              if (p.locked) state.speed = 0;
              pair(10, .02 * state.speed);
              break;
            case 'supply': pair(.2, p.volts, source); break;
            case 'buzzer': pair(500); break;
            case 'servo': pair(250); break;
            case 'sonar': pair(333); break;
            case 'bridge': pair(1000); break;
          }
          if (['supply', 'servo', 'bridge', 'sonar'].includes(type) && net(last) !== ground)
            faults.add(id + ' has no common ground. Connect ' + last + ' to board GND.');
        }
        points.forEach(net);
        function unsolved() {
          faults.add('No consistent circuit solution. Check the wiring.');
          return Object.assign(cpu, { solved: false, readings: {}, voltage: {}, current: {}, flows: [], faults: report() });
        }
        let x = solve(edges, nets.size);
        if (!x) return unsolved();
        const V = key => x[net(key)];
        const count = edges.length;
        for (const p of parts) {
          const k = p.id + '.', g = k + 'GND';
          if (p.type === 'bridge' && net(g) === ground && V(k + 'V') > 2) {
            for (const i of [1, 2]) add(k + 'OUT' + i, V(k + 'IN' + i) > 1.5 ? k + 'V' : g, 1);
          }
          if (p.type === 'sonar' && net(g) === ground && V(k + 'V') >= 4)
            add(k + 'echo', memory[p.id].echo ? k + 'V' : g, 50);
        }
        if (edges.length !== count) x = solve(edges, nets.size);
        if (!x) return unsolved();
        const balance = {};
        const driven = new Set([ground, rail]);
        for (const e of edges) {
          balance[e.from] = (balance[e.from] || 0) + e.i;
          balance[e.to] = (balance[e.to] || 0) - e.i;
          if (e.source && !e.pin && (e.a === e.b || Math.abs(e.i) > 2)) record(e.from, 'Short circuit or heavy load at ' + e.from + '. Disconnect power and check the return wire.', Math.abs(e.i), 'A');
          if (e.pin && Math.abs(e.i) > model.recommended) {
            record('current' + e.pin, 'Pin ' + e.pin + (e.clamp ? ' reached its current limit.' : ' exceeds 20 mA.') + ' Add resistance or use a driver.', Math.abs(e.i) * 1000, 'mA');
            if (e.a === ground || e.a === rail || edges.some(o => o.pin && o.a === e.a && o.v !== e.v))
              faults.add('Short circuit at pin ' + e.pin + '. Separate the outputs and supply wires.');
          }
        }
        for (let j = 0; j < nets.size; j++) {
          const before = driven.size;
          for (const e of edges) {
            if (e.diode && !e.on) continue;
            if (driven.has(e.a)) driven.add(e.b);
            if (driven.has(e.b)) driven.add(e.a);
          }
          if (before === driven.size) break;
        }
        if (x[rail] > model.volts + .3) record('rail', 'Supply exceeds ' + model.volts + ' V. Disconnect the external source.', x[rail], 'V');
        for (const key of points) {
          voltage[key] = (voltage[key] || 0) + V(key) * weight;
          current[key] = (current[key] || 0) + (balance[key] || 0) * weight;
          if (!key.startsWith('board.') || isNaN(+key.slice(6))) continue;
          const n = +key.slice(6);
          if (model.strap.includes(n)) faults.add('Pin ' + n + ' sets the boot mode. Check its level at reset.');
          if (model.flash.includes(n)) faults.add('Pin ' + n + ' connects to flash memory. Move this wire.');
          if (V(key) > model.volts + .3) record('voltage' + n, 'Pin ' + n + ' exceeds ' + model.volts + ' V. Use a voltage divider.', V(key), 'V');
          if (pins[n]?.mode === 'input' && !driven.has(net(key))) faults.add('Floating input on pin ' + n + '. Give it a path to ground or use INPUT_PULLUP.');
          if (pins[n]?.mode === 'output' && parts.some(p => p.type === 'motor' && ['+', '-'].some(t => connected(key, p.id + '.' + t))))
            faults.add('A motor is wired straight to pin ' + n + '. Use an H-bridge and a separate supply.');
        }
        for (const p of parts) {
          const { id, type } = p, state = memory[id];
          const keys = terminals(type).map(t => id + '.' + t);
          const amps = balance[keys[0]] || 0;
          if (type === 'led') state.peak = Math.max(state.peak || 0, amps);
          if (type === 'led' && amps > .02) { state.dead = true; failed = true; }
          if (state.dead) faults.add(id + ' burned out above 20 mA. Add a series resistor, then replace the LED.');
          const r = readings[id] ||= { voltage: 0, current: 0, power: 0 };
          r.power += weight * (V(keys[0]) - V(keys.at(-1))) * amps;
          r.voltage += weight * (V(keys[0]) - V(keys.at(-1)));
          r.current += weight * amps;
        }
        const seen = new Set();
        function sum(u) {
          seen.add(u);
          let total = balance[u] || 0;
          for (const [v, i, sign] of adj.get(u)) if (!seen.has(v)) {
            const sub = sum(v);
            flows[i] += weight * sign * sub;
            total += sub;
          }
          return total;
        }
        for (const u of adj.keys()) if (!seen.has(u)) sum(u);
      }
      // Re-solve the open circuit immediately, keeping the cause of the failure.
      if (failed) {
        elapsed -= dt * 1e6;
        cpu.step(dt);
        cpu.faults = [...new Set([...faults, ...cpu.faults])];
        return cpu;
      }
      for (const p of parts) {
        const s = memory[p.id], r = readings[p.id];
        if (p.type === 'capacitor' && dt) s.chargeV = r.voltage;
        if (p.type === 'motor') {
          // J dω/dt = Kt I - bω, exact for constant terminal voltage.
          const damping = .00002 + .02 ** 2 / 10;
          const steady = .02 * r.voltage / (10 * damping);
          s.speed = p.locked ? 0 : steady + (s.speed - steady) * Math.exp(-dt * damping / .00001);
          s.angle = (s.angle + s.speed * dt) % (2 * Math.PI);
        }
        if (p.type === 'servo' && r.voltage >= 3 && connected(p.id + '.GND', 'board.GND')) {
          const pin = Object.keys(pins).find(n => connected('board.' + n, p.id + '.signal'));
          const target = pins[pin]?.servo;
          if (target != null) s.angle += Math.sign(target - s.angle) * Math.min(360 * dt, Math.abs(target - s.angle));
        }
        if (p.type === 'buzzer') {
          const pin = Object.keys(pins).find(n => connected('board.' + n, p.id + '.+'));
          s.hz = Math.abs(r.current) > 1e-6 ? pins[pin]?.tone || 0 : 0;
        }
        Object.assign(r, s);
      }
      Object.assign(cpu, { solved: true, readings, voltage, current, flows, faults: report() });
      return cpu;
    },
  };
  return cpu.step();
}
