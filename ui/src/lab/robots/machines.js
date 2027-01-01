/**
 * What each robot can do. A machine controls the motors of its model many times per second (tick) and offers commands to
 * programs. A command either answers at once, or returns { done(), value() } when it takes time.
 */
import { asNumber, inputs, tuple } from './lang';
import { TRACK, balancer, rover, together } from './models';

const DEG = 180 / Math.PI;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const wrap = (a) => ((a + 540) % 360) - 180;
const round = (x, d = 3) => Number(x.toFixed(d));

/** Random numbers that are the same each time, so a program that worked works again. */
function chance(seed = 7) {
  let s = seed;
  const next = () => { s = (s * 1664525 + 1013904223) % 4294967296; return s / 4294967296; };
  return { next, normal: () => Math.sqrt(-2 * Math.log(next() + 1e-12)) * Math.cos(2 * Math.PI * next()) };
}

class Machine {
  constructor(world, { fault } = {}) {
    this.w = world;
    this.fault = fault || null; // { kind, ... }: something is broken on purpose
    this.noise = chance();
    this.log = []; // { time, text, kind }: what the robot refused or could not do
    this.start = world.time;
  }

  note(text, kind = 'warn') {
    const index = this.log.findIndex(l => l.text === text);
    const prior = index < 0 ? null : this.log.splice(index, 1)[0];
    this.log.push({ time: this.w.time - this.start, text, kind, count: (prior?.count || 0) + 1 });
    if (this.log.length > 60) this.log.shift();
  }

  limit(value, from, to, name, unit = '') {
    const v = asNumber(value, name);
    if (v < from || v > to) {
      this.note(name === 'torque' ? `The motors reached their torque limit (${to} Nm).`
        : `${name} ${round(v, 2)}${unit} is outside the safe range (${round(from, 2)} to ${round(to, 2)}${unit}), so it was limited.`);
      return clamp(v, from, to);
    }
    return v;
  }

  /** Waits until ready() or until the time is up. */
  until(ready, limit, late, value) {
    const from = this.w.time;
    return { done: () => { if (ready()) return true; if (this.w.time - from > limit) { if (late) this.note(late); return true; } return false; }, value };
  }

  halt() {}
}

// ---- rover -----------------------------------------------------------------------

export class Rover extends Machine {
  constructor(world, options = {}) {
    super(world, options);
    this.hasLine = options.place === 'line';
    this.radius = options.wheel || 0.033;
    this.volts = options.volts || 7.4;
    this.sides = [['left', 'left_back'], ['right', 'right_back']].map((s) => s.filter((x) => world.id('actuator', x) >= 0));
    this.track = Math.abs(world.data.xpos[world.id('body', 'left') * 3 + 1] - world.data.xpos[world.id('body', 'right') * 3 + 1]);
    this.top = Math.min(1.2, 0.85 * (options.topSpeed || 26 * this.radius));
    this.unloaded = (options.topSpeed || 26 * this.radius) / this.radius; // rad/s of an unloaded wheel at full voltage
    this.want = [0, 0];
    this.sum = [0, 0];
    this.now = [0, 0];
    this.last = this.sides.map((s) => world.angle(s[0]));
    this.used = [0, 0];
    this.heading = 0;
    this.drift = options.fault?.kind === 'gyro' ? 3.5 : 0;
    this.next = 0;
  }

  /** Encoders count steps, so a wheel's angle comes in small jumps. */
  wheel(side) {
    const steps = 960 / (2 * Math.PI);
    const seen = Math.round(this.w.angle(this.sides[side][0]) * steps) / steps;
    return this.fault?.kind === 'encoder' && side === 0 ? seen * 0.8 : seen;
  }

  tick() {
    const { w } = this;
    if (w.time < this.next) return;
    const dt = 0.01;
    this.next = w.time + dt - 1e-9;
    this.heading += (w.sensor('gyro')[2] * DEG + this.drift + this.noise.normal() * 0.05) * dt;
    this.move?.(dt);
    [0, 1].forEach((i) => {
      const angle = this.wheel(i);
      this.now[i] += (((angle - this.last[i]) / dt) * this.radius - this.now[i]) * 0.35;
      this.last[i] = angle;
      const off = this.want[i] - this.now[i];
      const feed = (this.want[i] / this.radius / this.unloaded) * this.volts;
      const u = feed + off * 9 + this.sum[i] * 45;
      if (Math.abs(u) < this.volts || Math.sign(off) !== Math.sign(u)) this.sum[i] += off * dt;
      this.used[i] = clamp(u, -this.volts, this.volts);
      this.sides[i].forEach((name) => w.control(name, this.used[i] * (this.fault?.kind === 'motor' && i === 1 ? 0.55 : 1)));
    });
  }

  drive(left, right) { this.want = [left, right]; }

  /** What the integral learned while driving would push on after the stop. From zero it learns to hold, also on a slope. */
  halt() { this.move = null; if (this.want[0] || this.want[1]) this.sum = [0, 0]; this.drive(0, 0); }

  gone() { return ((this.wheel(0) + this.wheel(1)) / 2) * this.radius; }

  distance(side = 'front') {
    const turn = { front: 0, left: 90, right: -90, back: 180 }[side];
    if (turn === undefined) throw new Error('distance() looks "front", "left", "right" or "back".');
    const { w } = this;
    const from = w.site(side === 'front' ? 'front' : 'imu');
    const m = w.turned('robot');
    if (side !== 'front') from[2] += 0.03;
    // The sound spreads like a cone: the nearest thing in it answers.
    const near = Math.min(...[-10, -5, 0, 5, 10].map((a) => { const r = (turn + a) / DEG; const [c, s] = [Math.cos(r), Math.sin(r)]; return w.ray(from, [m[0] * c + m[1] * s, m[3] * c + m[4] * s, m[6] * c + m[7] * s], w.id('body', 'robot')); }));
    if (this.fault?.kind === 'eyes') return this.noise.next() < 0.35 ? 0.02 : near > 4 ? null : round(near + this.noise.normal() * 0.03);
    return near > 4 ? null : round(Math.max(0.02, near + this.noise.normal() * 0.002)); // an HC-SR04 sees 2 cm to 4 m
  }

  /** How far the line is to the left (-1) or right (+1) of the nose, null when it is lost. */
  line() {
    if (!this.hasLine) return null;
    const m = this.w.turned('robot');
    const c = this.w.body('robot');
    const nose = [c[0] + m[0] * 0.075, c[1] + m[3] * 0.075];
    let best = [Infinity, 0];
    for (let i = 1; i < TRACK.length; i += 1) {
      const [p, q] = [TRACK[i - 1], TRACK[i]];
      const d = [q[0] - p[0], q[1] - p[1]];
      const t = clamp(((nose[0] - p[0]) * d[0] + (nose[1] - p[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2), 0, 1);
      const off = [p[0] + t * d[0] - nose[0], p[1] + t * d[1] - nose[1]];
      const far = Math.hypot(...off);
      if (far < best[0]) best = [far, off[0] * m[1] + off[1] * m[4]];
    }
    return best[0] > 0.05 ? null : round(clamp(-best[1] / 0.035 + this.noise.normal() * 0.01, -1, 1), 2);
  }

  members() {
    const m = this;
    const go = (distance, speed) => {
      const from = m.gone();
      const aim = m.heading;
      const way = Math.sign(distance);
      const far = Math.abs(distance);
      let now = 0;
      m.move = (dt) => {
        const left = far - Math.abs(m.gone() - from);
        now = Math.min(speed, now + 0.6 * dt, Math.sqrt(Math.max(0, 2 * 0.5 * left)) + 0.012);
        const steer = clamp(wrap(aim - m.heading) * 0.012, -0.12, 0.12);
        m.drive(way * now - steer, way * now + steer);
      };
      return m.until(() => { if (far - Math.abs(m.gone() - from) > 0.002) return false; m.halt(); return true; }, far / speed + far * 2 + 3, 'The rover did not get as far as asked. Is it stuck, or too heavy for its motors?', () => { m.halt(); return null; });
    };
    return {
      forward: (...a) => { const i = inputs(a, ['distance', 'speed'], { speed: 0.3 }); return go(m.limit(i.distance, -5, 5, 'distance', ' m'), m.limit(i.speed, 0.05, m.top, 'speed', ' m/s')); },
      back: (...a) => { const i = inputs(a, ['distance', 'speed'], { speed: 0.3 }); return go(-m.limit(i.distance, -5, 5, 'distance', ' m'), m.limit(i.speed, 0.05, m.top, 'speed', ' m/s')); },
      turn: (...a) => {
        const angle = m.limit(inputs(a, ['angle']).angle, -1080, 1080, 'angle', '°');
        const aim = m.heading + angle;
        m.move = () => { const off = aim - m.heading; const v = Math.sign(off) * clamp(Math.abs(off) * 0.004, 0.02, 0.2); m.drive(-v, v); };
        return m.until(() => { if (Math.abs(aim - m.heading) > 0.8 || Math.abs(m.w.sensor('gyro')[2]) > 0.4) return false; m.halt(); return true; }, Math.abs(angle) / 45 + 3, 'The rover did not finish its turn.', () => { m.halt(); return null; });
      },
      drive: (...a) => { const i = inputs(a, ['left', 'right']); m.move = null; m.drive(m.limit(i.left, -m.top, m.top, 'left', ' m/s'), m.limit(i.right, -m.top, m.top, 'right', ' m/s')); },
      stop: () => { m.halt(); return m.until(() => Math.abs(m.now[0]) + Math.abs(m.now[1]) < 0.02, 1); },
      distance: (...a) => m.distance(inputs(a, ['side'], { side: 'front' }).side),
      heading: () => round(m.heading, 1), wheels: () => tuple(round(m.wheel(0) * m.radius), round(m.wheel(1) * m.radius)), speed: () => round((m.now[0] + m.now[1]) / 2), line: () => m.line(), volts: () => tuple(round(m.used[0], 2), round(m.used[1], 2)),
    };
  }

  state() { const p = this.w.body('robot'); return { x: p[0], y: p[1], z: p[2], heading: this.heading, left: this.now[0], right: this.now[1], volts: [...this.used], torque: this.sides.map((s) => s.reduce((sum, n) => sum + this.w.force(n), 0)) }; }
}

// ---- arm -------------------------------------------------------------------------

/** People's angles: shoulder 0 lies forward and 90 points up, elbow and wrist 0 are straight. The model counts differently. */
const ARM = [['base', 'Rotation', 1, 0], ['shoulder', 'Pitch', -1, 0], ['elbow', 'Elbow', 1, 0], ['wrist', 'Wrist_Pitch', 1, 0], ['roll', 'Wrist_Roll', 1, 90], ['gripper', 'Jaw', 1, 0]];
const HOME = { base: 0, shoulder: 90, elbow: 90, wrist: 90, roll: 0, gripper: 20 };

export class Arm extends Machine {
  constructor(world, options = {}) {
    super(world, options);
    const m = world.model;
    this.parts = ARM.map(([name, joint, sign, zero]) => {
      const j = world.id('joint', joint);
      const ends = [m.jnt_range[j * 2], m.jnt_range[j * 2 + 1]].map((q) => sign * q * DEG + zero).sort((a, b) => a - b);
      return { name, joint, sign, zero, from: ends[0], to: ends[1], q: m.jnt_qposadr[j], v: m.jnt_dofadr[j] };
    });
    this.aim = { ...HOME };
    this.goal = { ...HOME };
    this.rate = 90;
    this.parts.forEach((p) => { world.data.qpos[p.q] = this.inner(p, HOME[p.name]); world.control(p.joint, this.inner(p, HOME[p.name])); });
    world.forward();
    this.trial = new world.mj.MjData(m); // for calculating positions without moving the robot
    this.jp = new world.mj.DoubleBuffer(3 * m.nv);
    this.jr = new world.mj.DoubleBuffer(3 * m.nv);
  }

  free() { this.trial.delete(); this.jp.delete(); this.jr.delete(); }

  inner(p, degrees) { return ((degrees - p.zero) * p.sign) / DEG; }

  outer(p, q) { return p.sign * q * DEG + p.zero; }

  angle(p) { return this.outer(p, this.w.data.qpos[p.q]); }

  tick() {
    const step = this.rate * this.w.dt;
    this.parts.forEach((p) => {
      const off = this.goal[p.name] - this.aim[p.name];
      this.aim[p.name] += clamp(off, -step * (p.name === 'gripper' ? 1.6 : 1), step * (p.name === 'gripper' ? 1.6 : 1));
      let send = this.aim[p.name];
      if (this.fault?.kind === 'horn' && p.name === 'elbow') send += 14; // the servo horn sits one tooth off
      this.w.control(p.joint, this.inner(p, clamp(send, p.from, p.to)));
    });
  }

  arrived(names) { return names.every((n) => { const p = this.parts.find((x) => x.name === n); return Math.abs(this.goal[n] - this.aim[n]) < 0.01 && Math.abs(this.w.data.qvel[p.v]) < 0.06; }); }

  move(targets, value) {
    const names = Object.keys(targets);
    names.forEach((n) => { const p = this.parts.find((x) => x.name === n); this.goal[n] = this.limit(targets[n], p.from, p.to, n, '°'); });
    const far = Math.max(...names.map((n) => Math.abs(this.goal[n] - this.aim[n])));
    const from = this.w.time;
    return this.until(() => this.w.time - from > 0.08 && this.arrived(names), far / this.rate + 1.2, null, value);
  }

  /** Where the fingertips are, seen from the foot of the arm: x forward, y left, z up. */
  tip(data = this.w.data) {
    const i = this.w.id('site', 'grip') * 3;
    const p = data.site_xpos;
    return [-p[i + 1], p[i], p[i + 2]].map((x) => round(x, 4));
  }

  /** Angles that bring the fingertips to a point: small steps downhill on the distance, with damping near stretched poses. */
  solve([x, y, z], tilt) {
    const { w, trial } = this;
    const { mj, model } = w;
    const aim = [y, -x, z];
    const five = this.parts.slice(0, 4);
    const site = w.id('site', 'grip');
    let best = null;
    const base = clamp(Math.atan2(y, x - 0.045) * DEG, this.parts[0].from, this.parts[0].to);
    for (const [s, e] of [[this.aim.shoulder, this.aim.elbow], [100, 90], [60, 60], [120, 120]]) {
      const a = [base, s, e, clamp(s - e - tilt, this.parts[3].from, this.parts[3].to)];
      let off;
      for (let round_ = 0; round_ < 60; round_ += 1) {
        trial.qpos.set(w.data.qpos);
        five.forEach((p, i) => { trial.qpos[p.q] = this.inner(p, a[i]); });
        mj.mj_kinematics(model, trial);
        mj.mj_comPos(model, trial);
        const at = trial.site_xpos.slice(site * 3, site * 3 + 3);
        const lean = (a[1] - a[2] - a[3] - tilt) / DEG;
        off = [aim[0] - at[0], aim[1] - at[1], aim[2] - at[2], -lean * 0.1];
        const far = Math.hypot(off[0], off[1], off[2]);
        const score = far + Math.abs(lean) * 0.02;
        if (!best || score < best.score - 1e-9) best = { score, far, lean: Math.abs(lean) * DEG, a: [...a] };
        if (far < 0.0004 && Math.abs(lean) < 0.004) break;
        mj.mj_jacSite(model, trial, this.jp, this.jr, site);
        const jp = this.jp.GetView();
        const J = [0, 1, 2].map((r) => five.map((p) => (jp[r * model.nv + p.v] * p.sign) / 1));
        J.push([0, 0.1, -0.1, -0.1]);
        const turn = downhill(J, off, 0.012);
        five.forEach((p, i) => { a[i] = clamp(a[i] + clamp(turn[i], -0.35, 0.35) * DEG, p.from, p.to); });
      }
      if (best.far < 0.002 && best.lean < 1) break;
    }
    return best;
  }

  holding() {
    const m = this.w.model;
    const jaws = [this.w.id('body', 'Fixed_Jaw'), this.w.id('body', 'Moving_Jaw')];
    const held = new Map();
    this.w.contacts().forEach((c) => [[c.a, c.b], [c.b, c.a]].forEach(([jaw, thing]) => { const j = jaws.indexOf(m.geom_bodyid[jaw]); const b = m.geom_bodyid[thing]; if (j >= 0 && b > 0 && !jaws.includes(b) && c.force > 0.05) held.set(b, (held.get(b) || 0) | (j + 1)); }));
    const found = [...held].find(([, both]) => both === 3);
    return found ? this.w.name('body', found[0]) : null;
  }

  halt() { this.parts.forEach((p) => { this.goal[p.name] = this.aim[p.name]; }); }

  members() {
    const m = this;
    const names = m.parts.map((p) => p.name);
    const grip = (to) => { m.goal.gripper = to; const from = m.w.time; return m.until(() => m.w.time - from > 0.25 && Math.abs(m.w.data.qvel[m.parts[5].v]) < 0.05, 1.4); };
    return {
      move: (...a) => {
        const given = inputs(a, names, Object.fromEntries(names.map((n) => [n, null])));
        const set = Object.fromEntries(Object.entries(given).filter(([, v]) => v !== null));
        if (!Object.keys(set).length) throw new Error(`Say which joint and how far, for example move(elbow=45). Joints: ${names.join(', ')}.`);
        return m.move(set);
      },
      move_to: (...a) => {
        const i = inputs(a, ['x', 'y', 'z', 'tilt'], { tilt: null });
        const to = [asNumber(i.x, 'x'), asNumber(i.y, 'y'), asNumber(i.z, 'z')];
        if (to[2] < 0.014) { m.note('The fingers reach 12 mm below this point, so it stays at least 14 mm above the table.'); to[2] = 0.014; }
        // Hand straight down if that works, otherwise as steep as the joints allow.
        let found = null;
        for (const tilt of i.tilt === null ? [-90, -75, -60, -45, -25, 0, 30] : [asNumber(i.tilt, 'tilt')]) { const s = m.solve(to, tilt); if (!found || s.far < found.far) found = s; if (found.far < 0.002 && s.lean < 2) break; }
        if (found.far > 0.006) { const reach = Math.hypot(...to); throw new Error(`The arm cannot reach (${to.map((x) => round(x)).join(', ')})${reach > 0.4 ? `: that is ${round(reach, 2)} m away and it reaches about 0.4 m.` : ' without passing a joint limit.'}`); }
        const [base, shoulder, elbow, wrist] = found.a;
        return m.move({ base, shoulder, elbow, wrist });
      },
      open: () => grip(70), close: () => grip(-9), home: () => m.move({ ...HOME, gripper: m.goal.gripper }),
      speed: (...a) => { m.rate = m.limit(inputs(a, ['degrees_per_second']).degrees_per_second, 5, 220, 'speed', '°/s'); },
      position: () => tuple(...m.tip().map((x) => round(x))), angles: () => new Map(m.parts.map((p) => [p.name, round(m.angle(p), 1)])),
      load: (...a) => {
        const { joint } = inputs(a, ['joint']);
        const p = m.parts.find((x) => x.name === joint);
        if (!p) throw new Error(`There is no joint "${joint}". Joints: ${names.join(', ')}.`);
        const reading = round(Math.abs(m.w.force(p.joint)), 2);
        if (joint === 'shoulder' && m.arrived(names)) m.shoulderReading = { angle: m.angle(p), reading };
        return reading;
      },
      holding: () => m.holding(),
      see: (...a) => { const { thing } = inputs(a, ['thing']); if (!['red', 'blue', 'yellow'].includes(thing) || m.w.id('body', thing) < 0) return null; const p = m.w.body(thing); return tuple(...[-p[1], p[0], p[2]].map((x) => round(x + m.noise.normal() * (m.fault?.kind === 'camera' ? 0.012 : 0.0004)))); },
    };
  }

  state() { return { tip: this.tip(), angles: Object.fromEntries(this.parts.map((p) => [p.name, this.angle(p)])), goal: { ...this.goal }, load: Object.fromEntries(this.parts.map((p) => [p.name, this.w.force(p.joint)])), holding: this.holding() }; }
}

/** One damped step: solves (J Jt + d²) k = off, and returns Jt k. */
function downhill(J, off, damp) {
  const k = J.length;
  const A = J.map((r, i) => [...J.map((s, j) => r.reduce((sum, x, c) => sum + x * s[c], 0) + (i === j ? damp * damp : 0)), off[i]]);
  for (let i = 0; i < k; i += 1) {
    let p = i;
    for (let r = i + 1; r < k; r += 1) if (Math.abs(A[r][i]) > Math.abs(A[p][i])) p = r;
    [A[i], A[p]] = [A[p], A[i]];
    for (let r = 0; r < k; r += 1) if (r !== i) { const f = A[r][i] / A[i][i]; for (let c = i; c <= k; c += 1) A[r][c] -= f * A[i][c]; }
  }
  const y = A.map((r, i) => r[k] / r[i]);
  return J[0].map((_, c) => J.reduce((sum, r, i) => sum + r[c] * y[i], 0));
}

// ---- drone -----------------------------------------------------------------------

export class Drone extends Machine {
  constructor(world, options = {}) {
    super(world, options);
    this.mass = world.model.body_mass[world.id('body', 'cf2')];
    this.aim = [0, 0, 0];
    this.goal = [0, 0, 0];
    this.turn = 0;
    this.on = false;
    this.pid = { kp: 6, ki: 1.5, kd: 4.2 }; // for height and place: force per metre and mass
    this.sum = [0, 0, 0];
    this.thrust = [0, 0, 0, 0];
    this.next = 0;
  }

  tick() {
    const { w } = this;
    if (w.time < this.next) return;
    const dt = 0.004;
    this.next = w.time + dt - 1e-9;
    const p = w.body('cf2');
    const v = w.data.qvel;
    const R = w.turned('cf2');
    if (this.landing && p[2] <= 0.022) this.on = false;
    if (this.on && R[8] < 0.2) { this.on = false; this.note('The drone tipped over, so the motors were switched off.', 'bad'); }
    if (!this.on) { this.thrust = [0, 0, 0, 0]; for (let i = 0; i < 4; i += 1) w.control(`m${i + 1}`, 0); return; }
    const g = this.goal.map((x, i) => x - this.aim[i]);
    const far = Math.hypot(...g);
    if (far > 1e-6) { const s = Math.min(1, ((this.landing ? 0.25 : 0.6) * dt) / far); this.aim = this.aim.map((x, i) => x + g[i] * s); }
    const { kp, ki, kd } = this.pid;
    const push = [0, 1, 2].map((i) => {
      const off = this.aim[i] - p[i];
      if (Math.abs(off) < 0.1) this.sum[i] = clamp(this.sum[i] + off * dt, -0.6, 0.6); // only near the goal, or it winds up on the way
      return clamp(kp * off + ki * this.sum[i] - kd * v[i], -4, 4);
    });
    push[2] += 9.81;
    // Tilt towards where the push should go: only the propellers' direction moves a drone sideways.
    const total = this.mass * (push[0] * R[2] + push[1] * R[5] + push[2] * R[8]);
    const size = Math.hypot(...push);
    const up = push.map((x) => x / size);
    const yaw = this.turn / DEG;
    const y = cross(up, [Math.cos(yaw), Math.sin(yaw), 0]);
    const ny = Math.hypot(...y);
    const yb = y.map((x) => x / ny);
    const xb = cross(yb, up);
    const D = [xb[0], yb[0], up[0], xb[1], yb[1], up[1], xb[2], yb[2], up[2]];
    const dot = (A, i, B, j) => A[i] * B[j] + A[i + 3] * B[j + 3] + A[i + 6] * B[j + 6];
    const lean = [(dot(D, 2, R, 1) - dot(D, 1, R, 2)) / 2, (dot(D, 0, R, 2) - dot(D, 2, R, 0)) / 2, (dot(D, 1, R, 0) - dot(D, 0, R, 1)) / 2];
    const spin = w.sensor('body_gyro');
    const J = [2.3951e-5, 2.3951e-5, 3.2347e-5];
    const twist = [0, 1, 2].map((i) => J[i] * (-(i === 2 ? 60 : 420) * lean[i] - (i === 2 ? 14 : 34) * (spin[i] + (this.fault?.kind === 'imu' ? this.noise.normal() * 1.2 : 0))));
    // Four propellers at 45 degrees: which push makes this lift and these three twists?
    const a = 0.0325;
    const c = 0.006;
    const [lift, tx, ty, tz] = [total / 4, twist[0] / (4 * a), twist[1] / (4 * a), twist[2] / (4 * c)];
    this.thrust = [lift - tx - ty - tz, lift - tx + ty + tz, lift + tx + ty - tz, lift + tx - ty + tz].map((x) => clamp(x, 0, 0.15));
    this.thrust.forEach((x, i) => w.control(`m${i + 1}`, x * (this.fault?.kind === 'propeller' && i === 1 ? 0.72 : 1)));
  }

  halt() { if (this.on) { const p = this.w.body('cf2'); this.goal = [p[0], p[1], 0]; this.landing = true; } }

  members() {
    const m = this;
    const fly = (to, limit) => { m.goal = to; const far = Math.hypot(...to.map((x, i) => x - m.aim[i])); return m.until(() => !m.on || (Math.hypot(...m.w.body('cf2').map((x, i) => x - to[i])) < 0.04 && Math.hypot(...m.w.data.qvel.slice(0, 3)) < 0.12), limit ?? far / 0.6 + 4, 'The drone did not reach its place in time.'); };
    const ready = () => { if (!m.on) throw new Error('The drone is on the ground. Use take_off() first.'); };
    return {
      take_off: (...a) => { const h = m.limit(inputs(a, ['height'], { height: 0.5 }).height, 0.15, 2, 'height', ' m'); const p = m.w.body('cf2'); m.on = true; m.landing = false; m.sum = [0, 0, 0]; m.aim = [...p]; return fly([p[0], p[1], h]); },
      go_to: (...a) => { ready(); const i = inputs(a, ['x', 'y', 'z']); return fly([m.limit(i.x, -4, 4, 'x', ' m'), m.limit(i.y, -4, 4, 'y', ' m'), m.limit(i.z, 0.15, 2.5, 'z', ' m')]); },
      move: (...a) => { ready(); const i = inputs(a, ['x', 'y', 'z'], { x: 0, y: 0, z: 0 }); return fly([m.limit(m.goal[0] + asNumber(i.x, 'x'), -4, 4, 'x', ' m'), m.limit(m.goal[1] + asNumber(i.y, 'y'), -4, 4, 'y', ' m'), m.limit(m.goal[2] + asNumber(i.z, 'z'), 0.15, 2.5, 'z', ' m')]); },
      turn: (...a) => {
        ready();
        const angle = m.limit(inputs(a, ['angle']).angle, -360, 360, 'angle', '°');
        const yaw = () => { const r = m.w.turned('cf2'); return Math.atan2(r[3], r[0]) * DEG; };
        let last = yaw();
        let remaining = angle;
        return m.until(() => {
          const now = yaw();
          remaining -= wrap(now - last);
          last = now;
          m.turn = now + clamp(remaining, -35, 35);
          return Math.abs(remaining) < 1 && Math.abs(m.w.sensor('body_gyro')[2]) < 0.08;
        }, Math.abs(angle) / 60 + 3, 'The drone did not finish its turn.');
      },
      land: () => { ready(); const p = m.w.body('cf2'); m.landing = true; m.goal = [m.goal[0], m.goal[1], 0.0]; return m.until(() => { if (m.w.body('cf2')[2] > 0.022) return false; m.on = false; return true; }, p[2] / 0.25 + 4, null, () => { m.on = false; return null; }); },
      tune: (...a) => { const i = inputs(a, ['kp', 'ki', 'kd'], m.pid); m.pid = { kp: m.limit(i.kp, 0, 60, 'kp'), ki: m.limit(i.ki, 0, 30, 'ki'), kd: m.limit(i.kd, 0, 30, 'kd') }; },
      position: () => tuple(...Array.from(m.w.body('cf2')).map((x) => round(x + m.noise.normal() * 0.001))), height: () => round(m.w.body('cf2')[2]), tilt: () => round(Math.acos(clamp(m.w.turned('cf2')[8], -1, 1)) * DEG, 1), motors: () => tuple(...m.thrust.map((x) => round((x / 0.15) * 100, 0))), flying: () => m.on,
    };
  }

  state() { const p = this.w.body('cf2'); const R = this.w.turned('cf2'); return { x: p[0], y: p[1], z: p[2], aim: [...this.aim], tilt: Math.acos(clamp(R[8], -1, 1)) * DEG, motors: this.thrust.map((x) => (x / 0.15) * 100), on: this.on }; }
}
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

// ---- dog -------------------------------------------------------------------------

const LEGS = [['FR', 1, -1, 0.5], ['FL', 1, 1, 0], ['RR', -1, -1, 0], ['RL', -1, 1, 0.5]]; // diagonal legs step together: a trot
const [HIP, UPPER, LOWER] = [0.08, 0.213, 0.213];

export class Dog extends Machine {
  constructor(world, options = {}) {
    super(world, options);
    this.height = 0.27;
    this.want = [0, 0, 0]; // forward, left (m/s), turning (rad/s)
    this.now = [0, 0, 0];
    this.phase = 0;
    this.lean = [0, 0];
    this.pose = null;
    const crouch = [0, 0.9, -1.8];
    LEGS.forEach(([leg]) => ['hip', 'thigh', 'calf'].forEach((part, i) => { world.data.qpos[world.model.jnt_qposadr[world.id('joint', `${leg}_${part}_joint`)]] = crouch[i]; }));
    world.data.qpos[2] = this.height + 0.02;
    world.forward();
  }

  tilt() { const R = this.w.turned('trunk'); return [Math.atan2(R[7], R[8]), Math.asin(clamp(-R[6], -1, 1))]; }

  yaw() { const R = this.w.turned('trunk'); return Math.atan2(R[3], R[0]); }

  tick() {
    const { w } = this;
    const { dt } = w;
    this.now = this.now.map((v, i) => v + clamp(this.want[i] - v, -(i === 2 ? 3 : 0.8) * dt, (i === 2 ? 3 : 0.8) * dt));
    const walking = this.now.some((v) => Math.abs(v) > 0.02) || this.want.some((v) => Math.abs(v) > 0.02);
    const period = 0.42;
    if (walking) this.phase = (this.phase + dt / period) % 1;
    else if (this.phase !== 0) { this.phase += dt / period; if (this.phase >= 1) this.phase = 0; }
    const stepping = this.phase !== 0 || walking;
    const [roll, pitch] = this.tilt();
    const R = w.turned('trunk');
    const vel = [0, 1].map((i) => w.data.qvel[0] * R[i] + w.data.qvel[1] * R[i + 3] + w.data.qvel[2] * R[i + 6]);
    this.level = (this.level ?? this.height) + clamp(this.height - (this.level ?? this.height), -0.25 * dt, 0.25 * dt);
    LEGS.forEach(([leg, front, side, offset]) => {
      const at = (this.phase + offset) % 1;
      const vx = this.now[0] - this.now[2] * side * 0.13;
      const vy = this.now[1] + this.now[2] * front * 0.19;
      const half = period / 4;
      let x = 0;
      let y = 0;
      let lift = 0;
      if (stepping) {
        const stance = at < 0.5;
        const s = stance ? at / 0.5 : (at - 0.5) / 0.5;
        const reach = stance ? 1 - 2 * s : -Math.cos(Math.PI * s);
        const catchX = clamp((vel[0] - this.now[0]) * 0.09, -0.06, 0.06);
        const catchY = clamp((vel[1] - this.now[1]) * 0.1, -0.06, 0.06);
        x = vx * half * reach + catchX * (stance ? 1 : s);
        y = vy * half * reach + catchY * (stance ? 1 : s);
        lift = stance ? 0 : 0.07 * Math.sin(Math.PI * s);
      }
// Feet under a sinking corner push down more.
      const z = -this.level + lift - (front * 0.19 * Math.sin(clamp(pitch, -0.3, 0.3)) - side * 0.13 * Math.sin(clamp(roll, -0.3, 0.3))) * 0.7 + (this.pose === 'sit' && front < 0 ? 0.12 : 0);
      const [a, b, c] = leg3(x - 0.01, y, z, side);
      const weak = this.fault?.kind === 'knee' && leg === 'FL';
      w.control(`${leg}_hip`, a);
      w.control(`${leg}_thigh`, b);
      w.control(`${leg}_calf`, weak ? c * 0.86 : c);
    });
    if (Math.abs(roll) > 1 || Math.abs(pitch) > 1) { if (!this.fell) this.note('The dog fell over. Press Start over and try a lower speed.', 'bad'); this.fell = true; this.want = [0, 0, 0]; }
  }

  halt() { this.want = [0, 0, 0]; }

  members() {
    const m = this;
    const still = (t) => { const from = m.w.time; return m.until(() => m.w.time - from > t, t + 0.1); };
    const walk = (a) => { const i = inputs(a, ['forward', 'left', 'turn'], { forward: 0, left: 0, turn: 0 }); return [m.limit(i.forward, -0.4, 0.6, 'forward', ' m/s'), m.limit(i.left, -0.25, 0.25, 'left', ' m/s'), m.limit(i.turn, -60, 60, 'turn', '°/s') / DEG]; };
    return {
      walk: (...a) => { m.pose = null; m.want = walk(a); },
      stop: () => { m.halt(); return still(0.8); },
      forward: (...a) => { const i = inputs(a, ['distance', 'speed'], { speed: 0.35 }); const d = m.limit(i.distance, -5, 5, 'distance', ' m'); const v = m.limit(i.speed, 0.1, 0.6, 'speed', ' m/s'); const [x, y] = m.w.body('trunk'); const aim = m.yaw(); m.pose = null; return m.until(() => { const p = m.w.body('trunk'); const gone = (p[0] - x) * Math.cos(aim) + (p[1] - y) * Math.sin(aim); const side = -(p[0] - x) * Math.sin(aim) + (p[1] - y) * Math.cos(aim); m.want = [Math.sign(d) * v, clamp(-side * 0.8, -0.1, 0.1), clamp(wrap((aim - m.yaw()) * DEG) / DEG * 2, -0.6, 0.6)]; if (Math.sign(d) * gone < Math.abs(d) - 0.04 && !m.fell) return false; m.halt(); return true; }, Math.abs(d) / v * 1.8 + 4, 'The dog did not get as far as asked.', () => { m.halt(); return null; }); },
      turn: (...a) => { const d = m.limit(inputs(a, ['angle']).angle, -720, 720, 'angle', '°'); let last = m.yaw(); let sum = 0; m.pose = null; return m.until(() => { const y = m.yaw(); sum += wrap((y - last) * DEG); last = y; const off = d - sum; m.want = [0, 0, Math.sign(off) * clamp(Math.abs(off) / 25, 0.25, 0.9)]; if (Math.abs(off) > 3 && !m.fell) return false; m.halt(); return true; }, Math.abs(d) / 20 + 4, 'The dog did not finish its turn.', () => { m.halt(); return null; }); },
      sit: () => { m.halt(); m.pose = 'sit'; m.height = 0.24; return still(1.2); }, stand: () => { m.pose = null; m.height = 0.27; return still(1); },
      height: (...a) => { m.height = m.limit(inputs(a, ['metres']).metres, 0.16, 0.33, 'height', ' m'); return still(0.8); },
      position: () => tuple(...Array.from(m.w.body('trunk')).map((x) => round(x))), heading: () => round(m.yaw() * DEG, 1), tilt: () => tuple(...m.tilt().map((x) => round(x * DEG, 1))), feet: () => m.feet(),
    };
  }

  /** Which feet carry weight. */
  feet() { const m = this.w.model; const on = new Set(this.w.contacts().filter((c) => c.force > 5).flatMap((c) => [this.w.name('body', m.geom_bodyid[c.a]), this.w.name('body', m.geom_bodyid[c.b])])); return LEGS.map(([l]) => l).filter((l) => on.has(`${l}_calf`)); }

  state() { const p = this.w.body('trunk'); const [r, q] = this.tilt(); return { x: p[0], y: p[1], z: p[2], roll: r * DEG, pitch: q * DEG, heading: this.yaw() * DEG, feet: this.feet(), fell: !!this.fell }; }
}

/** Joint angles that put a foot at (x, y, z) from below its hip: y counts from where the foot stands when the leg is straight down. */
export function leg3(x, y, z, side) {
  const across = y + side * HIP;
  const down = Math.sqrt(Math.max(1e-4, across ** 2 + z ** 2 - HIP ** 2));
  const hip = Math.atan2(across, -z) - side * Math.atan2(HIP, down);
  const far = clamp(Math.hypot(x, down), 0.12, UPPER + LOWER - 0.004);
  const knee = -(Math.PI - Math.acos(clamp((UPPER ** 2 + LOWER ** 2 - far ** 2) / (2 * UPPER * LOWER), -1, 1)));
  const thigh = Math.atan2(-x, down) + Math.acos(clamp((UPPER ** 2 + far ** 2 - LOWER ** 2) / (2 * UPPER * far), -1, 1));
  return [hip, thigh, clamp(knee, -2.818, -0.888)];
}

// ---- balancer --------------------------------------------------------------------

export class Balancer extends Machine {
  constructor(world, options = {}) {
    super(world, options);
    const a = 2.5 / DEG / 2;
    world.data.qpos.set([Math.cos(a), 0, Math.sin(a), 0], 3); // starts leaning a little, as in life
    world.forward();
    this.torque = 0;
  }

  lean() { const R = this.w.turned('robot'); return Math.atan2(R[2], R[8]) * DEG; }

  tick(ended) {
    const weak = this.fault?.kind === 'motor' ? 0.4 : 1;
    if (Math.abs(this.lean()) > 60 && !this.fell) {
      this.fellAt = this.w.time;
      this.fell = true;
      this.torque = 0;
      if (!ended) this.note('It fell over. Press Run to try again.', 'bad');
    }
    ['left', 'right'].forEach((n) => this.w.control(n, this.fell ? 0 : this.torque * weak));
  }

  halt() { this.torque = 0; }

  gone() { return ((this.w.angle('left') + this.w.angle('right')) / 2 + this.lean() / DEG) * 0.04; }

  members() {
    const m = this;
    const drift = m.fault?.kind === 'gyro' ? 3 : 0;
    return {
      torque: (...a) => { m.torque = m.limit(inputs(a, ['newton_metres']).newton_metres, -0.18, 0.18, 'torque', ' Nm'); },
      tilt: () => round(m.lean() + drift + m.noise.normal() * 0.05, 3), tilt_speed: () => round(m.w.sensor('gyro')[1] * DEG + m.noise.normal() * 0.2, 2),
      position: () => round(m.gone(), 4), speed: () => round(((m.w.speed('left') + m.w.speed('right')) / 2) * 0.04, 3),
      push: (...a) => { m.w.data.qvel[0] += m.limit(inputs(a, ['speed'], { speed: 0.2 }).speed, -0.6, 0.6, 'push', ' m/s'); }, fallen: () => !!m.fell,
    };
  }

  state() { const p = this.w.body('robot'); return { x: p[0], tilt: this.lean(), position: this.gone(), torque: this.torque, fell: !!this.fell }; }
}

// ---- all of them -----------------------------------------------------------------

const DRONE_MOTORS = `<actuator>${[[1, -1, 1], [-1, -1, -1], [-1, 1, 1], [1, 1, -1]].map(([x, y, s], i) => `<motor name="m${i + 1}" site="m${i + 1}" gear="0 0 1 0 0 ${-s * 0.006}" ctrllimited="true" ctrlrange="0 0.15"/>`).join('')}</actuator>`;
const DRONE_SITES = [[1, -1], [-1, -1], [-1, 1], [1, 1]].map(([x, y], i) => `<site name="m${i + 1}" pos="${x * 0.0325} ${y * 0.0325} 0.01" size="0.002" rgba="0 0 0 0"/>`).join('');

export const MACHINES = {
  rover: { title: 'Rover', Machine: Rover, build: (given, place, options) => together(rover(options), place), places: ['room', 'wall', 'maze', 'line', 'ramp', 'empty'], eye: [-0.75, 0.75, 0.95], target: [0.25, 0.02, 0], follow: 'robot', folder: null },
  arm: { title: 'Robot arm', Machine: Arm, build: (given, place) => together(given.replace('<geom type="mesh" mesh="Fixed_Jaw" class="visual"/>', '<site name="grip" pos="-0.007 -0.094 0" size="0.002" rgba="0 0 0 0"/><geom type="mesh" mesh="Fixed_Jaw" class="visual"/>'), place).replace(/<geom name="goal" type="cylinder" pos="([\d.-]+) ([\d.-]+)/, (_, x, y) => `<geom name="goal" type="cylinder" pos="${y} ${-x}`).replace(/<body name="(red|blue|yellow)" pos="([\d.-]+) ([\d.-]+)/g, (_, c, x, y) => `<body name="${c}" pos="${y} ${-x}`), places: ['table', 'empty'], eye: [0.42, 0.36, 0.5], target: [0, 0.1, 0.13], folder: 'arm' },
  balancer: { title: 'Balancing robot', Machine: Balancer, build: (given, place) => together(balancer, place), places: ['empty'], eye: [0.25, 0.28, 0.6], target: [0, 0.09, 0], follow: 'robot', folder: null },
  drone: { title: 'Drone', Machine: Drone, build: (given, place) => together(given.replace(/<actuator>[\s\S]*?<\/actuator>/, DRONE_MOTORS).replace('<site name="actuation"/>', DRONE_SITES), place), places: ['hoops', 'empty'], eye: [-0.55, 0.65, 0.8], target: [0.2, 0.3, -0.1], follow: 'cf2', folder: 'drone' },
  dog: { title: 'Robot dog', Machine: Dog, build: (given, place) => together(given.replace('<material name="dark" rgba="0.2 0.2 0.2 1"/>', '<material name="dark" rgba="0.44 0.46 0.5 1"/>').replace('</actuator>', '</actuator><sensor><gyro name="gyro" site="imu"/></sensor>'), place), places: ['empty', 'steps'], eye: [-1.1, 0.8, 1.3], target: [0.1, 0.2, 0], follow: 'trunk', folder: 'dog' },
};
