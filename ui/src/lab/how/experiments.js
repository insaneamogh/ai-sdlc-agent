import * as p from './physics.js';

const { rad, turn, rpm } = p;
export const fmt = (n, digits = 2) => (typeof n === 'number' ? String(+n.toFixed(digits)) : n);
const series = (n, f) => Array.from({ length: n }, (_, i) => f(i));
const input = (label, unit, min, max, value, step = 1) => ({ label, unit, min, max, value, step });
const voltage = input('Supply', 'V', 2, 12, 6, 0.5);
const mass = input('Load', 'kg', 0, 2, 0.6, 0.05);
const speed = input('Input speed', 'rpm', 0, 300, 90, 5);
const torque = input('Input torque', 'N·m', 0, 0.5, 0.1, 0.01);
const drive = input('Load', 'mN·m', 0, 120, 20);
const angle = input('Shoulder', '°', -180, 180, 25);
const elbow = input('Elbow', '°', -180, 180, 55);
const chart = (axis, lines, marker) => ({ axis, lines, marker });
const switchMode = (label, first, second) => ({ label, options: [first, second].map((label, value) => ({ label, value })) });

function motor(brushless) {
  return {
    inputs: [voltage, drive],
    playback: '1/100 speed',
    run([v, load]) {
      const m = p.motor(v, load / 1000);
      const curve = series(81, (i) => p.motor(v, (m.stall * i) / 80));
      return {
        ...m,
        readings: [
          ['Speed', rpm(m.omega), 'rpm'],
          ['Current', m.current, 'A'],
          ['Coil heat', m.heat, 'W'],
          ['Efficiency', 100 * m.efficiency, '%'],
        ],
        plot: chart(
          `Load 0 to ${fmt(m.stall * 1000)} mN·m`,
          { 'Efficiency (%)': curve.map((x) => 100 * x.efficiency) },
          Math.min(1, load / (1000 * m.stall))
        ),
        warning: !m.omega && 'Stalled. Current heats the winding even though the shaft is still.',
        formula: `I = min(V/R, (τ + τf)/Kt) = min(${v}/2, (${load / 1000} + 0.003)/0.02) = ${fmt(m.current, 3)} A
E = V − IR = ${v} − ${fmt(m.current, 3)} × 2 = ${fmt(m.emf)} V
ω = E/Ke = ${fmt(m.omega)} rad/s. Without load, ${fmt(rpm(m.noLoad))} rpm.
τstall = Kt V/R − τf = ${fmt(m.stall * 1000)} mN·m
I²R = ${fmt(m.heat)} W. η = τω/VI = ${fmt(m.efficiency * 100)}%.
Peak η = ${fmt(m.peak * 100)}% at ${fmt(m.peakLoad * 1000)} mN·m.${brushless ? ` Electrical frequency = 2ω/2π = ${fmt(m.omega / Math.PI)} Hz.` : ''}`,
      };
    },
  };
}

function controller(timing) {
  return {
    inputs: timing
      ? [input('Update period', 'ms', 5, 150, 65, 5), input('Jitter range', '%', 0, 90, 60, 5), mass]
      : [
          input('P · present error', '', 0, 18, 6, 0.25),
          input('I · accumulated error', '', 0, 24, 5, 0.25),
          input('D · damping', '', 0, 2, 0.45, 0.05),
          mass,
        ],
    mode: !timing && switchMode('Integral limit', 'Allow wind-up', 'Limit wind-up'),
    playback: '6 s replay',
    run(values, mode) {
      const [a, b, c, d] = values;
      const config = timing
        ? { kp: 6, ki: 5, kd: 0.45, mass: c, period: a / 1000, jitter: b / 100, protect: true }
        : { kp: a, ki: b, kd: c, mass: d, protect: !!mode };
      const m = p.joint(config);
      const last = m.trace.at(-1);
      const reference = timing && p.joint({ ...config, jitter: 0 });
      const longest = Math.max(...m.intervals) * 1000;
      return {
        ...m,
        mass: config.mass,
        duration: 6,
        readings: [
          ['Overshoot', m.overshoot / rad, '°'],
          ['Error at 6 s', m.error / rad, '°'],
          ...(timing
            ? [
                ['Longest gap', longest, 'ms'],
                ['Updates', m.intervals.length],
              ]
            : [
                ['At torque limit', m.clipped, 's'],
                ['I term at 6 s', b * last.integral, 'N·m'],
              ]),
        ],
        plot: chart('0 to 6 s', {
          'Angle (°)': m.trace.map((x) => x.angle / rad),
          Goal: [60, 60],
          ...(timing && { 'Even timing': reference.trace.map((x) => x.angle / rad) }),
        }),
        warning: config.mass * p.g * 0.15 * Math.sin(m.target) > 1.4 && 'Gravity needs more than 1.4 N·m at the goal. Reduce the load.',
        formula: `τ = clip(${config.kp}e + ${config.ki}∫e dt − ${config.kd}ω, ±1.4 N·m)
J = 0.015 + ${config.mass} × 0.15² = ${fmt(0.015 + config.mass * 0.15 ** 2, 5)} kg·m²
Jα = τ − 0.09ω − ${config.mass} × 9.80665 × 0.15 sin θ
At 6 s, e = π/3 − ${fmt(last.angle, 4)} = ${fmt(m.error, 4)} rad. Last command = ${fmt(last.drive, 3)} N·m.
${timing ? `Δt = ${a} ms ± ${b}%, rounded to 1 ms. Longest sampled gap = ${fmt(longest)} ms.` : `Integral contribution = ${b} × ${fmt(last.integral, 4)} = ${fmt(b * last.integral, 3)} N·m.`}`,
      };
    },
  };
}

export const experiments = {
  dc: motor(false),
  bldc: motor(true),
  stepper: {
    inputs: [
      input('Step pulses', 'Hz', 0, 1500, 300, 10),
      input('Load', 'N·m', 0, 0.6, 0.18, 0.01),
      input('Phase current', 'A', 0.2, 1.5, 1, 0.05),
    ],
    playback: '1/10 speed',
    run([rate, load, current]) {
      const m = p.stepper(rate, load, current);
      return {
        ...m,
        rate,
        readings: [
          ['Available', m.available, 'N·m'],
          ['Speed', rpm(m.omega), 'rpm'],
          ['Pulses lost in 1 s', m.lost ? rate : 0],
          ['Step angle', 1.8, '°'],
        ],
        warning: m.lost && 'Load exceeds available torque. This model loses synchronism completely.',
        plot: chart(
          '0 to 1500 Hz',
          { 'Torque (N·m)': series(101, (i) => p.stepper(15 * i, load, current).available), Load: [load, load] },
          rate / 1500
        ),
        formula: `fₑ = ${rate}/4 = ${rate / 4} Hz
τmax ≈ 0.4 × ${current}/√(1 + (2πfₑ × 0.003/2)²) = ${fmt(m.available, 3)} N·m
Command = 60 × ${rate}/200 = ${fmt((60 * rate) / 200)} rpm. Load = ${load} N·m.`,
      };
    },
  },
  servo: {
    inputs: [input('Pulse width', 'µs', 1000, 2000, 1750, 10), input('Opposing torque', 'N·m', 0, 0.18, 0.06, 0.005)],
    playback: 'Slow replay',
    run([pulse, load]) {
      const m = p.servo(pulse / 1e6, load);
      const trace = series(201, (i) => m.angle * (1 - Math.exp((-i * 0.01) / 0.18)));
      return {
        ...m,
        trace,
        duration: 4,
        readings: [
          ['Request', m.target / rad, '°'],
          ['Held angle', m.angle / rad, '°'],
          ['Error', m.error / rad, '°'],
          ['Feedback', 5 * (m.angle / Math.PI + 0.5), 'V'],
        ],
        plot: chart('0 to 2 s', { 'Angle (°)': trace.map((a) => a / rad), Goal: [m.target / rad, m.target / rad] }),
        formula: `θ* = (${pulse} − 1500) × 0.18° = ${fmt(m.target / rad)}°
θ∞ = clip(θ* − ${load}/3 rad, ±90°) = ${fmt(m.angle / rad)}°
Vpot = 5(θ∞/π + 0.5) = ${fmt(5 * (m.angle / Math.PI + 0.5))} V`,
      };
    },
  },
  gears: {
    inputs: [speed, torque, input('Output play', '°', 0, 8, 2, 0.25)],
    mode: switchMode('Gear arrangement', 'Spur pair', 'Planetary'),
    playback: '1/5 speed',
    run([n, t, play], mode) {
      const omega = (n * turn) / 60;
      const m = p.gearTrain(omega, t, 12, 36, !!mode);
      return {
        ...m,
        omega,
        play: play * rad,
        planetary: !!mode,
        readings: [
          ['Reduction', m.ratio + '∶1'],
          ['Output speed', rpm(m.speed), 'rpm'],
          ['Output torque', fmt(m.torque, 3), 'N·m'],
          ['Take-up at input', play * m.ratio, '°'],
        ],
        duration: 8,
        plot: chart('One reversal · 8 s', {
          'Output (°)': series(161, (i) => p.gearAngles({ ...m, omega, play: play * rad, planetary: !!mode }, i / 20).output / rad),
        }),
        formula: `i = ${mode ? '1 + ' : ''}36/12 = ${m.ratio}
n₂ = ${mode ? '' : '−'}${n}/${m.ratio} = ${fmt(rpm(m.speed))} rpm
|τ₂| = ${t} × ${m.ratio} × 0.92 = ${fmt(m.torque, 3)} N·m. Dead travel = ${play}° × ${m.ratio} = ${play * m.ratio}°.`,
      };
    },
  },
  linear: {
    inputs: [speed, torque, input('Travel per turn', 'mm', 2, 10, 5)],
    playback: '20 mm stroke',
    run([n, t, mm]) {
      const omega = (n * turn) / 60,
        m = p.screw(omega, t, mm / 1000);
      return {
        ...m,
        omega,
        mm,
        readings: [
          ['Travel speed', m.speed * 1000, 'mm/s'],
          ['Push force', m.force, 'N'],
          ['Turns per stroke', 20 / mm],
          ['Output', m.force * m.speed, 'W'],
        ],
        plot: chart('Lead from 2 to 10 mm', { 'Force (N)': series(81, (i) => p.screw(omega, t, (2 + i / 10) / 1000).force) }, (mm - 2) / 8),
        formula: `v = ${mm / 1000} × ${n}/60 = ${fmt(m.speed, 5)} m/s
F = 2π × 0.35 × ${t}/${mm / 1000} = ${fmt(m.force)} N`,
      };
    },
  },
  revolute: {
    inputs: [input('Angle from level', '°', -100, 100, 25), mass, input('Arm length', 'cm', 8, 24, 18)],
    run([angle, mass, cm]) {
      const m = p.hinge(angle * rad, mass, cm / 100);
      return {
        ...m,
        cm,
        mass,
        warning: m.stopped && 'At the mechanical stop. The arm cannot move past 70° either way.',
        readings: [
          ['Actual angle', m.angle / rad, '°'],
          ['Holding torque', m.torque, 'N·m'],
          ['Weight', mass * p.g, 'N'],
          ['Horizontal reach', cm * Math.cos(m.angle), 'cm'],
        ],
        plot: chart(
          'Request from −100° to 100°',
          { 'Torque (N·m)': series(101, (i) => p.hinge((2 * i - 100) * rad, mass, cm / 100).torque) },
          (angle + 100) / 200
        ),
        formula: `θ = clip(${angle}°, ±70°) = ${fmt(m.angle / rad)}°
τhold = ${mass} × 9.80665 × ${cm / 100} × cos(${fmt(m.angle / rad)}°) = ${fmt(m.torque, 3)} N·m`,
      };
    },
  },
  prismatic: {
    inputs: [input('Requested travel', 'mm', -30, 230, 120, 5), mass, input('Rail incline', '°', 0, 90, 20)],
    run([mm, mass, tilt]) {
      const m = p.slide(mm / 1000, mass, tilt * rad);
      return {
        ...m,
        tilt: tilt * rad,
        mass,
        warning: m.stopped && 'End stop reached. Travel is limited to 0 through 200 mm.',
        readings: [
          ['Actual travel', m.position * 1000, 'mm'],
          ['Holding force', m.force, 'N'],
          ['Rise', m.position * Math.sin(tilt * rad) * 1000, 'mm'],
          ['Rail load', mass * p.g * Math.cos(tilt * rad), 'N'],
        ],
        plot: chart('Incline from 0° to 90°', { 'Holding force (N)': series(91, (i) => p.slide(mm / 1000, mass, i * rad).force) }, tilt / 90),
        formula: `s = clip(${mm / 1000}, 0, 0.2) = ${fmt(m.position, 3)} m
F∥ = ${mass} × 9.80665 × sin(${tilt}°) = ${fmt(m.force, 3)} N`,
      };
    },
  },
  arm: {
    mode: switchMode('Solve for', 'Find tip', 'Find angles'),
    inputs: [angle, elbow],
    alternate: ['Target x', 'Target y'].map((name, i) => input(name, 'cm', -32, 32, i ? 12 : 20)),
    run([u, v], mode) {
      const point = mode ? { x: u / 100, y: v / 100 } : p.forward(u * rad, v * rad);
      const angles = mode ? p.inverse(point.x, point.y) : { a: u * rad, b: v * rad };
      const { x, y } = point,
        { a, b } = angles || {};
      return {
        ...point,
        ...angles,
        reachable: !!angles,
        warning: !angles && 'Outside the blue band. No pair of angles reaches this target.',
        readings: [
          [mode ? 'Target x' : 'Tip x', x * 100, 'cm'],
          [mode ? 'Target y' : 'Tip y', y * 100, 'cm'],
          ['Shoulder', angles ? a / rad : 'None', angles ? '°' : ''],
          ['Elbow', angles ? b / rad : 'None', angles ? '°' : ''],
        ],
        plot: chart(
          'Elbow from 0° to 180°',
          {
            'Reach (cm)': series(181, (i) => {
              const pos = p.forward(0, i * rad);
              return 100 * Math.hypot(pos.x, pos.y);
            }),
          },
          angles ? Math.abs(b) / Math.PI : undefined
        ),
        formula: `r = √(${fmt(x, 4)}² + ${fmt(y, 4)}²) = ${fmt(Math.hypot(x, y), 4)} m. Reach requires 0.06 ≤ r ≤ 0.30 m.
${
  angles
    ? `x = 0.18 cos a + 0.12 cos(a+b) = ${fmt(x, 4)} m
y = 0.18 sin a + 0.12 sin(a+b) = ${fmt(y, 4)} m
cos b = (r² − 0.18² − 0.12²)/(2 × 0.18 × 0.12) = ${fmt(Math.cos(b), 4)}
a = atan2(y,x) − atan2(0.12 sin b, 0.18 + 0.12 cos b) = ${fmt(a, 4)} rad`
    : 'No real solution for b.'
}`,
      };
    },
  },
  encoder: {
    inputs: [input('Shaft travel', 'edges', -96, 96, 36), input('Skip every Nth edge', '', 0, 10, 5)],
    playback: '3 s replay',
    run([edges, skip]) {
      const m = p.encoder(edges, 24, skip);
      return {
        ...m,
        duration: 3,
        edges,
        readings: [
          ['Decoded count', m.count],
          ['Invalid jumps', m.invalid],
          ['True angle', m.trueAngle / rad, '°'],
          ['Measured angle', m.angle / rad, '°'],
        ],
        plot: {
          axis: 'Full shaft travel',
          stepped: true,
          lines: Object.fromEntries(
            ['A', 'B'].map((name, i) => [
              name,
              series(
                Math.max(2, 2 * Math.abs(edges) + 1),
                (j) => ((m.samples[Math.min(Math.round(j / 2), Math.abs(edges))] >> (1 - i)) & 1) + (1 - i) * 1.4
              ),
            ])
          ),
        },
        formula: `θ = 360° × ${m.count}/(4 × 24) = ${fmt(m.angle / rad)}°
Error = (${m.count} − ${edges}) × 3.75° = ${fmt((m.angle - m.trueAngle) / rad)}°`,
      };
    },
  },
  imu: {
    inputs: [input('Gyro bias', '°/s', -5, 5, 2, 0.1), input('Tilt noise', '±°', 0, 15, 6, 0.5), input('Filter time', 's', 0.01, 3, 0.5, 0.01)],
    playback: '10 s replay',
    run([bias, noise, tau]) {
      const trace = p.imu(bias * rad, noise * rad, tau),
        last = trace.at(-1);
      return {
        trace,
        duration: 10,
        readings: [
          ['True tilt at 10 s', last.truth / rad, '°'],
          ['Gyro alone', last.gyro / rad, '°'],
          ['Blended tilt', last.estimate / rad, '°'],
          ['Blended error', (last.estimate - last.truth) / rad, '°'],
        ],
        plot: chart('0 to 10 s', {
          'Blend (°)': trace.map((d) => d.estimate / rad),
          Gyro: trace.map((d) => d.gyro / rad),
          Tilt: trace.map((d) => d.accel / rad),
        }),
        formula: `α = ${tau}/(${tau} + 0.01) = ${fmt(tau / (tau + 0.01), 4)}
θ = α(θprev + ωgyro × 0.01) + (1 − α)θacc
Bias adds ${bias} × 10 = ${bias * 10}° in 10 s. Final blend = ${fmt(last.estimate / rad)}°.`,
      };
    },
  },
  ultrasonic: {
    inputs: [input('Gap', 'cm', 10, 300, 120, 5), input('Air temperature', '°C', -10, 45, 20)],
    playback: '1/200 speed',
    run([cm, temp]) {
      const m = p.echo(cm / 100, temp);
      return {
        ...m,
        cm,
        readings: [
          ['Round trip', m.time * 1000, 'ms'],
          ['Sound speed', m.speed, 'm/s'],
          ['Using 343 m/s', m.apparent * 100, 'cm'],
          ['Error', m.apparent * 100 - cm, 'cm'],
        ],
        plot: chart(
          'Air from −10°C to 45°C',
          { 'Error (cm)': series(56, (i) => p.echo(cm / 100, i - 10).apparent * 100 - cm) },
          (temp + 10) / 55
        ),
        formula: `c ≈ 331.3 + 0.606 × ${temp} = ${fmt(m.speed)} m/s
t = 2 × ${cm / 100}/${fmt(m.speed)} = ${fmt(m.time * 1000, 3)} ms
343t/2 = ${fmt(m.apparent, 4)} m`,
      };
    },
  },
  lidar: {
    inputs: [
      input('Scanner x', 'm', -1.5, 1.5, -0.6, 0.1),
      input('Scanner y', 'm', -1, 0.3, -0.3, 0.1),
      input('Rays per turn', '', 36, 360, 180, 12),
    ],
    playback: '4 s sweep',
    run([x, y, n]) {
      const hits = series(n, (i) => p.castRay(x, y, (i * turn) / n)),
        distances = hits.map((h) => h.distance);
      return {
        x,
        y,
        hits,
        duration: 4,
        readings: [
          ['Nearest hit', Math.min(...distances), 'm'],
          ['Farthest hit', Math.max(...distances), 'm'],
          ['Spacing', 360 / n, '°'],
          ['At 0°', hits[0].distance, 'm'],
        ],
        plot: chart('One turn from +x', { 'Range (m)': distances }),
        formula: `Δθ = 360°/${n} = ${fmt(360 / n)}°
Hit = (${x}, ${y}) + r(cos θ, sin θ). At 0°, r = ${fmt(hits[0].distance)} m, giving (${fmt(hits[0].x)}, ${fmt(hits[0].y)}) m.`,
      };
    },
  },
  camera: {
    inputs: [
      input('Focal length', 'mm', 2, 16, 5, 0.5),
      input('Object distance', 'm', 0.5, 4, 2, 0.1),
      input('Sideways offset', 'm', -1, 1, 0.6, 0.05),
    ],
    run([mm, z, x]) {
      const m = p.camera(mm / 1000, z, x);
      return {
        ...m,
        mm,
        z,
        x,
        warning: !m.visible && 'The image falls outside the sensor. Move back or shorten the focal length.',
        readings: [
          ['Horizontal view', m.field / rad, '°'],
          ['Image offset', m.image * 1000, 'mm'],
          ['Scene width', (2 * z * 0.0032) / (mm / 1000), 'm'],
          ['On sensor', m.visible ? 'Yes' : 'No'],
        ],
        plot: chart(
          'Focal length from 2 to 16 mm',
          { 'View (°)': series(141, (i) => p.camera((2 + i / 10) / 1000, z, x).field / rad) },
          (mm - 2) / 14
        ),
        formula: `FOV = 2 atan(6.4/(2 × ${mm})) = ${fmt(m.field / rad)}°
x′ = −fX/Z = −${mm} × ${x}/${z} = ${fmt(m.image * 1000)} mm`,
      };
    },
  },
  bridge: {
    inputs: [voltage, input('On time', '%', 0, 100, 65, 5), input('PWM frequency', 'Hz', 100, 2000, 500, 100)],
    mode: switchMode('Direction', 'Forward', 'Reverse'),
    fault: true,
    playback: '1/1000 speed',
    run([v, d, hz], mode, fault) {
      const direction = mode ? -1 : 1,
        duty = d / 100;
      const m = p.bridge(v, duty, direction, fault);
      return {
        v,
        duty,
        hz,
        direction,
        fault,
        duration: 2000 / hz,
        warning: m.average === null && 'Shoot-through. Two switches short the supply. This is a simulated fault only.',
        readings: [
          ['Mean voltage', m.average ?? 'Fault', m.average === null ? '' : 'V'],
          ['Period', 1000 / hz, 'ms'],
          ['On time', (1e6 * duty) / hz, 'µs'],
          ['Off time', (1e6 * (1 - duty)) / hz, 'µs'],
        ],
        plot: { axis: 'Two periods', stepped: true, lines: { 'On command': series(201, (i) => +(i % 100 < d)) } },
        formula: `T = 1/${hz} = ${fmt(1000 / hz, 3)} ms
${m.average === null ? 'Fault current depends on switch and supply resistance. The ideal model has no finite solution.' : `Vavg = ${direction} × ${v} × ${duty} = ${fmt(m.average)} V`}`,
      };
    },
  },
  battery: {
    inputs: [
      input('Current', 'A', 0.1, 12, 3, 0.1),
      input('Internal resistance', 'mΩ', 10, 250, 80, 5),
      input('Capacity', 'Ah', 0.5, 5, 2, 0.1),
      input('Discharge rating', 'C', 1, 10, 3),
    ],
    run([i, r, ah, c]) {
      const m = p.battery(7.4, r / 1000, ah * 3600, i, c);
      return {
        ...m,
        i,
        warning: i > m.limit && 'Above the rated current. The time estimate ignores overheating and protection cutoffs.',
        readings: [
          ['Under load', m.terminal, 'V'],
          ['Cell heat', m.heat, 'W'],
          ['Rated limit', m.limit, 'A'],
          ['Ideal run time', m.runtime / 60, 'min'],
        ],
        plot: chart('0 to 12 A', { 'Terminal (V)': [7.4, 7.4 - (12 * r) / 1000] }, i / 12),
        formula: `V = 7.4 − ${i} × ${r / 1000} = ${fmt(m.terminal, 3)} V. Heat = I²R = ${fmt(m.heat, 3)} W.
Imax = ${ah} × ${c} = ${fmt(m.limit)} A
t = ${fmt(ah * 3600)} C / ${i} A = ${fmt(m.runtime)} s`,
      };
    },
  },
  regulator: {
    inputs: [input('Input', 'V', 7, 20, 12, 0.5), input('Load current', 'A', 0, 2, 0.5, 0.05), input('Buck efficiency', '%', 70, 98, 90)],
    playback: '1/100000 speed',
    run([v, i, eff]) {
      const m = p.regulator(v, 5, i, eff / 100);
      return {
        ...m,
        i,
        readings: [
          ['Linear heat', m.linear, 'W'],
          ['Buck heat', m.buck, 'W'],
          ['Delivered', 5 * i, 'W'],
          ['Ideal on time', 100 * m.duty, '%'],
        ],
        plot: chart('0 to 2 A', { 'Linear (W)': [0, (v - 5) * 2], Buck: [0, 10 * (100 / eff - 1)] }, i / 2),
        formula: `Plin = (${v} − 5) × ${i} = ${fmt(m.linear)} W
Pbuck = 5 × ${i} × (1/${eff / 100} − 1) = ${fmt(m.buck, 3)} W
Ideal duty ≈ 5/${v} = ${fmt(100 * m.duty)}%`,
      };
    },
  },
  pid: controller(false),
  loop: controller(true),
};
