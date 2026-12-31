export const turn = 2 * Math.PI;
export const rad = turn / 360;
export const g = 9.80665;
export const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
export const rpm = (w) => (w * 60) / turn;

// Steady motoring quadrant. Constant drag, with equal SI torque and voltage constants.
export function motor(volts, load, R = 2, k = 0.02, drag = 0.003) {
  const stallCurrent = volts / R;
  const idle = Math.min(drag / k, stallCurrent);
  const stall = k * (stallCurrent - idle);
  const stalled = load >= stall - Number.EPSILON * stall;
  const current = stalled ? stallCurrent : idle + clamp(load, 0, stall) / k;
  const emf = Math.max(0, volts - current * R);
  const omega = stalled ? 0 : emf / k;
  const peakCurrent = Math.sqrt(idle * stallCurrent);
  return {
    stall,
    current,
    omega,
    emf,
    noLoad: (volts - idle * R) / k,
    heat: current ** 2 * R,
    power: load * omega,
    efficiency: current ? (load * omega) / (volts * current) : 0,
    peak: volts ? (1 - Math.sqrt(idle / stallCurrent)) ** 2 : 0,
    peakLoad: k * (peakCurrent - idle),
  };
}

const phases = [
  [1, -1, 0],
  [1, 0, -1],
  [0, 1, -1],
  [-1, 1, 0],
  [-1, 0, 1],
  [0, -1, 1],
];
export function commutate(angle, polePairs = 2) {
  return phases[((Math.floor((angle * polePairs * 6) / turn) % 6) + 6) % 6];
}

export function gearTrain(omega, torque, input, output, planetary = false, efficiency = 0.92) {
  const ratio = output / input + Number(planetary);
  return { ratio, speed: (omega * (planetary ? 1 : -1)) / ratio, torque: torque * ratio * efficiency };
}

// At reversal the input crosses the full clearance before loading the other tooth face.
export function gearAngles({ omega, ratio, play, planetary }, time) {
  const phase = time % 8;
  const input = (omega * Math.min(phase, 8 - phase)) / 5;
  const peak = Math.max(0, (omega * 4) / 5 / ratio - play);
  const travel = phase < 4 ? Math.max(0, input / ratio - play) : Math.min(peak, input / ratio);
  return { input, output: planetary ? travel : -travel, planetSpin: -3 * travel };
}

export function screwPosition(speed, lead, time) {
  const stroke = 0.02;
  const distance = stroke * (1 - Math.abs((((speed * time) / stroke) % 2) - 1));
  return { distance, angle: (-turn * distance) / lead };
}

export function stepper(rate, load, current) {
  // Sinusoidal RL current envelope with a fixed voltage budget, 200 full steps per turn.
  const available = (0.4 * current) / Math.hypot(1, (((turn * rate) / 4) * 0.003) / 2);
  const lost = load > available;
  return { available, lost, omega: lost ? 0 : (rate * turn) / 200 };
}

export function servo(pulse, load) {
  const target = clamp(((pulse - 0.0015) * Math.PI) / 0.001, -Math.PI / 2, Math.PI / 2);
  const angle = clamp(target - Math.min(load, 0.18) / 3, -Math.PI / 2, Math.PI / 2);
  return { target, angle, error: target - angle, overloaded: load > 0.18 };
}

export function screw(omega, torque, lead) {
  return { speed: (lead * omega) / turn, force: (0.35 * torque * turn) / lead };
}

export function hinge(request, mass, length) {
  const angle = clamp(request, -70 * rad, 70 * rad);
  return { angle, torque: mass * g * length * Math.cos(angle), stopped: angle !== request };
}

export function slide(request, mass, tilt) {
  const position = clamp(request, 0, 0.2);
  return { position, force: mass * g * Math.sin(tilt), stopped: request !== position };
}

export function forward(a, b, l1 = 0.18, l2 = 0.12) {
  return { x: l1 * Math.cos(a) + l2 * Math.cos(a + b), y: l1 * Math.sin(a) + l2 * Math.sin(a + b) };
}

export function inverse(x, y, l1 = 0.18, l2 = 0.12, branch = 1) {
  const c = (x * x + y * y - l1 * l1 - l2 * l2) / (2 * l1 * l2);
  if (Math.abs(c) > 1 + 1e-12) return null;
  const b = Math.sign(branch) * Math.acos(clamp(c, -1, 1));
  const a = Math.atan2(y, x) - Math.atan2(l2 * Math.sin(b), l1 + l2 * Math.cos(b));
  return { a, b };
}

const gray = [0, 2, 3, 1];
export const quadrature = (i) => gray[((i % 4) + 4) % 4];
export function decode(samples, cycles) {
  let count = 0,
    invalid = 0;
  for (let i = 1; i < samples.length; i++) {
    const d = (gray.indexOf(samples[i]) - gray.indexOf(samples[i - 1]) + 4) % 4;
    if (d === 2) invalid++;
    else count += d === 3 ? -1 : d;
  }
  return { count, invalid, angle: (count * turn) / (4 * cycles) };
}

export function encoder(edges, cycles, skip) {
  const samples = Array.from({ length: Math.abs(edges) + 1 }, (_, i) => quadrature(Math.sign(edges) * i));
  const seen = samples.filter((_, i) => !i || !skip || i % skip);
  return { ...decode(seen, cycles), samples, trueAngle: (edges * turn) / (4 * cycles) };
}

export function complementary(previous, rate, accelerationAngle, dt, tau) {
  const a = tau / (tau + dt);
  return a * (previous + rate * dt) + (1 - a) * accelerationAngle;
}

export function imu(bias, noise, tau) {
  const dt = 0.01;
  let gyro = 0,
    estimate = 0,
    seed = 17;
  return Array.from({ length: 1001 }, (_, i) => {
    const time = dt * i;
    const truth = 20 * rad * Math.sin(1.5 * time);
    const rate = 30 * rad * Math.cos(1.5 * time) + bias;
    seed = (1664525 * seed + 1013904223) >>> 0;
    const accel = truth + noise * (seed / 2147483648 - 1);
    if (i) {
      gyro += rate * dt;
      estimate = complementary(estimate, rate, accel, dt, tau);
    }
    return { truth, gyro, accel, estimate };
  });
}

export function echo(distance, temp) {
  const speed = 331.3 + 0.606 * temp;
  const time = (2 * distance) / speed;
  return { speed, time, apparent: (343 * time) / 2 };
}

// Horizontal section through the room. Each wall is a finite segment.
export const room = [
  [-2, -1.45],
  [2, -1.45],
  [2, 1.45],
  [0.6, 1.45],
  [0.6, 0.65],
  [-0.2, 0.65],
  [-0.2, 1.45],
  [-2, 1.45],
];
export function castRay(x, y, angle, walls = room) {
  const u = Math.cos(angle),
    v = Math.sin(angle);
  let distance = Infinity;
  walls.forEach(([ax, ay], i) => {
    const [bx, by] = walls[(i + 1) % walls.length];
    const dx = bx - ax,
      dy = by - ay;
    const det = u * dy - v * dx;
    if (Math.abs(det) < 1e-12) return;
    const t = ((ax - x) * dy - (ay - y) * dx) / det;
    const s = ((ax - x) * v - (ay - y) * u) / det;
    if (t >= 0 && s >= -1e-10 && s <= 1 + 1e-10) distance = Math.min(distance, t);
  });
  return Number.isFinite(distance) ? { distance, x: x + distance * u, y: y + distance * v } : null;
}

export function camera(focal, distance, offset, width = 0.0064) {
  const image = (-focal * offset) / distance;
  return { image, field: 2 * Math.atan(width / (2 * focal)), visible: Math.abs(image) <= width / 2 };
}

export function bridge(volts, duty, direction, fault, phase = 0) {
  const on = phase < duty;
  // A low-side pair shorts the winding during the off interval (slow decay).
  const highLeft = on && direction > 0,
    highRight = on && direction < 0;
  return {
    switches: [highLeft, !highLeft || fault, highRight, !highRight || fault],
    short: fault && on,
    average: fault && duty > 0 ? null : volts * direction * duty,
  };
}

export function battery(volts, resistance, charge, current, rating) {
  const sag = current * resistance;
  const limit = (rating * charge) / 3600;
  return { sag, terminal: volts - sag, heat: current * sag, limit, runtime: charge / current };
}

export function regulator(input, output, current, efficiency = 0.9) {
  const power = output * current;
  return { linear: (input - output) * current, buck: power * (1 / efficiency - 1), duty: output / input };
}

// Point load on a damped link. Zero hangs down. 1 ms plant steps, sampled controller.
export function joint({ kp, ki, kd, mass, period = 0.01, jitter = 0, protect = false }) {
  const dt = 0.001,
    target = Math.PI / 3,
    limit = 1.4;
  const inertia = 0.015 + mass * 0.15 ** 2;
  let angle = 0,
    velocity = 0,
    integral = 0,
    drive = 0,
    peak = 0,
    clipped = 0;
  let next = 0,
    previous = 0,
    lastAngle = 0,
    lastDt = period,
    seed = 42;
  const trace = [],
    intervals = [];
  for (let i = 0; i <= 6000; i++) {
    const error = target - angle;
    if (i === next) {
      const elapsed = (i - previous) * dt;
      if (i) intervals.push(elapsed);
      const derivative = i ? (angle - lastAngle) / elapsed : 0;
      const command = kp * error + ki * (integral + error * elapsed) - kd * derivative;
      if (!protect || Math.abs(command) <= limit || command * error <= 0) integral += error * elapsed;
      drive = clamp(kp * error + ki * integral - kd * derivative, -limit, limit);
      lastDt = elapsed || period;
      lastAngle = angle;
      previous = i;
      seed = (1664525 * seed + 1013904223) >>> 0;
      next += Math.max(1, Math.round((period * (1 + jitter * (seed / 2147483648 - 1))) / dt));
    }
    peak = Math.max(peak, angle);
    if (i % 10 === 0) trace.push({ angle, drive, integral, lastDt });
    if (i === 6000) break;
    if (Math.abs(drive) === limit) clipped += dt;
    const gravity = mass * g * 0.15 * Math.sin(angle);
    velocity += (dt * (drive - gravity - 0.09 * velocity)) / inertia;
    angle += dt * velocity;
  }
  return { trace, intervals, target, clipped, overshoot: Math.max(0, peak - target), error: target - angle };
}
