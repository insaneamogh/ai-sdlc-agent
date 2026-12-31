/** Robot models that are made from numbers instead of files, and the places robots drive in. All in MuJoCo's XML, SI units. */

const n = (x) => Number(x.toFixed(5));

export const tyreMass = 0.03;
export const casterMass = 0.02;

export const DEFAULT_ROVER = { length: 0.2, width: 0.13, wheel: 0.033, wheelWidth: 0.026, driven: 2, bodyMass: 0.42, batteryMass: 0.15, load: 0, volts: 7.4, motor: { stall: 0.12, speed: 26 }, grip: 0.9 };

/**
 * A rover with two or four driven wheels. A brushed motor is a straight line between stall torque and top speed:
 * torque = volts / rated * stall - speed / top * stall. That is exactly the "affine" actuator below, with volts as its input.
 */
export function rover(given = {}) {
  const o = { ...DEFAULT_ROVER, ...given };
  const z = o.wheel;
  const track = o.width + o.wheelWidth + 0.006;
  const front = o.driven === 4 ? o.length * 0.32 : o.length * 0.18;
  const gain = o.motor.stall / o.volts;
  const drag = o.motor.stall / o.motor.speed;
  const [l, w] = [o.length / 2, o.width / 2];
  const wheel = (name, x, side) => `
      <body name="${name}" pos="${n(x)} ${n((side * track) / 2)} 0">
        <joint name="${name}" type="hinge" axis="0 1 0" damping="0.0004" armature="0.00004" frictionloss="0.004"/>
        <geom name="${name}_tyre" type="cylinder" size="${n(o.wheel)} ${n(o.wheelWidth / 2)}" quat="0.7071 0.7071 0 0" mass="${tyreMass}" priority="1" rgba="0.09 0.09 0.1 1" friction="${o.grip} 0.01 0.001" condim="4"/>
        <geom type="cylinder" size="${n(o.wheel * 0.62)} ${n(o.wheelWidth / 2 + 0.0008)}" quat="0.7071 0.7071 0 0" class="look" rgba="0.93 0.68 0.12 1"/>
        ${[0, 60, 120].map((a) => `<geom type="box" size="${n(o.wheel * 0.6)} ${n(o.wheelWidth / 2 + 0.0014)} 0.0022" euler="0 ${a} 0" class="look" rgba="0.25 0.2 0.08 1"/>`).join('')}
      </body>`;
  const names = o.driven === 4 ? [['left', front, 1], ['right', front, -1], ['left_back', -front, 1], ['right_back', -front, -1]] : [['left', front, 1], ['right', front, -1]];
  const caster = o.driven === 4 ? '' : `<geom name="caster" type="sphere" size="0.012" pos="${n(-l * 0.78)} 0 ${n(0.012 - z)}" mass="${casterMass}" friction="0.02 0.001 0.0001" rgba="0.75 0.75 0.78 1" priority="1"/><geom type="cylinder" size="0.008 ${n(Math.max(0.002, (z - 0.012) / 2))}" pos="${n(-l * 0.78)} 0 ${n((0.012 - z) / 2 + 0.008)}" class="look" rgba="0.3 0.3 0.33 1"/>`;
  const deck = 0.018;
  return `<mujoco model="rover">
  <compiler angle="degree"/><option timestep="0.002" integrator="implicitfast"/>
  <default><default class="look"><geom contype="0" conaffinity="0" mass="0"/></default></default>
  <worldbody>
    <body name="robot" pos="0 0 ${n(z + 0.001)}">
      <freejoint/>
      <geom name="deck" type="box" size="${n(l)} ${n(w)} 0.0025" pos="0 0 ${deck}" mass="${n(o.bodyMass * 0.6)}" rgba="0.16 0.17 0.2 1"/>
      <geom name="top" type="box" size="${n(l * 0.92)} ${n(w * 0.92)} 0.002" pos="0 0 ${deck + 0.034}" mass="${n(o.bodyMass * 0.4)}" rgba="0.87 0.36 0.09 1"/>
      ${[[1, 1], [1, -1], [-1, 1], [-1, -1]].map(([a, b]) => `<geom type="cylinder" size="0.0025 0.016" pos="${n(a * l * 0.82)} ${n(b * w * 0.8)} ${deck + 0.018}" class="look" rgba="0.8 0.68 0.35 1"/>`).join('')}
      <geom name="battery" type="box" size="${n(Math.min(0.035, l * 0.5))} ${n(Math.min(0.02, w * 0.5))} 0.01" pos="${n(-l * 0.25)} 0 ${deck + 0.013}" mass="${n(o.batteryMass)}" rgba="0.2 0.42 0.78 1"/>
      <geom name="board" type="box" size="0.027 0.014 0.002" pos="${n(-l * 0.3)} 0 ${deck + 0.041}" class="look" rgba="0.06 0.36 0.29 1"/>
      <geom type="box" size="0.009 0.008 0.0022" pos="${n(-l * 0.3 + 0.012)} 0 ${deck + 0.045}" class="look" rgba="0.7 0.71 0.74 1"/>
      ${o.load > 0 ? `<geom name="load" type="box" size="0.03 0.03 0.02" pos="${n(l * 0.35)} 0 ${deck + 0.057}" mass="${n(o.load)}" rgba="0.55 0.57 0.62 1"/>` : ''}
      ${names.map(([, x, side]) => `<geom type="cylinder" size="0.011 0.018" pos="${n(x)} ${n(side * (w - 0.02))} 0" quat="0.7071 0.7071 0 0" class="look" rgba="0.75 0.76 0.8 1"/>`).join('')}
      <geom name="eyes" type="box" size="0.003 0.022 0.01" pos="${n(l - 0.002)} 0 ${deck + 0.013}" class="look" rgba="0.12 0.3 0.62 1"/>
      ${[1, -1].map((s) => `<geom type="cylinder" size="0.008 0.006" pos="${n(l + 0.005)} ${s * 0.0125} ${deck + 0.013}" quat="0.7071 0 0.7071 0" class="look" rgba="0.82 0.83 0.86 1"/>`).join('')}
      ${caster}
      <site name="imu" pos="0 0 ${deck}" size="0.003" rgba="0 0 0 0"/>
      <site name="front" pos="${n(l + 0.012)} 0 ${deck + 0.013}" size="0.002" rgba="0 0 0 0"/>
      ${names.map((x) => wheel(...x)).join('')}
    </body>
  </worldbody>
  <actuator>${names.map(([name]) => `
    <general name="${name}" joint="${name}" gainprm="${n(gain)}" biastype="affine" biasprm="0 0 ${(-drag).toFixed(7)}" ctrllimited="true" ctrlrange="${-o.volts} ${o.volts}"/>`).join('')}
  </actuator>
  <sensor><gyro name="gyro" site="imu"/><accelerometer name="accel" site="imu"/></sensor>
</mujoco>`;
}

/** Two wheels and a tall body: falls over unless its motors keep it up. */
export const balancer = `<mujoco model="balancer">
  <compiler angle="degree"/><option timestep="0.002" integrator="implicitfast"/>
  <default><default class="look"><geom contype="0" conaffinity="0" mass="0"/></default></default>
  <worldbody>
    <body name="robot" pos="0 0 0.0405">
      <freejoint/>
      <geom name="low" type="box" size="0.022 0.05 0.003" pos="0 0 0.02" mass="0.18" rgba="0.16 0.17 0.2 1"/>
      <geom name="middle" type="box" size="0.022 0.05 0.003" pos="0 0 0.085" mass="0.12" rgba="0.16 0.17 0.2 1"/>
      <geom name="high" type="box" size="0.022 0.05 0.003" pos="0 0 0.15" mass="0.1" rgba="0.87 0.36 0.09 1"/>
      <geom name="battery" type="box" size="0.013 0.035 0.01" pos="0 0 0.164" mass="0.16" rgba="0.2 0.42 0.78 1"/>
      <geom type="box" size="0.014 0.027 0.002" pos="0 0 0.09" class="look" rgba="0.06 0.36 0.29 1"/>
      ${[[1, 1], [1, -1], [-1, 1], [-1, -1]].map(([a, b]) => `<geom type="cylinder" size="0.0025 0.064" pos="${a * 0.018} ${b * 0.045} 0.085" class="look" rgba="0.8 0.68 0.35 1"/>`).join('')}
      ${[1, -1].map((s) => `<geom type="cylinder" size="0.012 0.02" pos="0 ${s * 0.032} 0" quat="0.7071 0.7071 0 0" class="look" rgba="0.75 0.76 0.8 1"/>`).join('')}
      <site name="imu" pos="0 0 0.09" size="0.003" rgba="0 0 0 0"/>
      ${[['left', 1], ['right', -1]].map(([name, s]) => `<body name="${name}" pos="0 ${s * 0.068} 0">
        <joint name="${name}" type="hinge" axis="0 1 0" damping="0.0003" armature="0.00005"/>
        <geom name="${name}_tyre" type="cylinder" size="0.04 0.012" quat="0.7071 0.7071 0 0" mass="0.045" rgba="0.09 0.09 0.1 1" friction="1 0.01 0.001"/>
        <geom type="cylinder" size="0.026 0.0128" quat="0.7071 0.7071 0 0" class="look" rgba="0.93 0.68 0.12 1"/>
        ${[0, 60, 120].map((a) => `<geom type="box" size="0.025 0.0134 0.002" euler="0 ${a} 0" class="look" rgba="0.25 0.2 0.08 1"/>`).join('')}</body>`).join('')}
    </body>
  </worldbody>
  <actuator><motor name="left" joint="left" ctrllimited="true" ctrlrange="-0.18 0.18"/><motor name="right" joint="right" ctrllimited="true" ctrlrange="-0.18 0.18"/></actuator>
  <sensor><gyro name="gyro" site="imu"/><accelerometer name="accel" site="imu"/></sensor>
</mujoco>`;

const FLOOR = '<geom name="floor" type="plane" size="0 0 0.05" rgba="0.12 0.12 0.13 1" friction="1 0.01 0.001"/>';
const box = (name, x, y, z, a, b, c, colour, more = '') => `<geom name="${name}" type="box" pos="${x} ${y} ${z}" size="${a} ${b} ${c}" rgba="${colour}" ${more}/>`;
const WALL = '0.36 0.38 0.43 1';
const wall = (i, x1, y1, x2, y2) => box(`wall${i}`, (x1 + x2) / 2, (y1 + y2) / 2, 0.06, Math.abs(x2 - x1) / 2 + 0.01, Math.abs(y2 - y1) / 2 + 0.01, 0.06, WALL);
const ring = [[-0.4, -1.2, 2.4, -1.2], [2.4, -1.2, 2.4, 1.2], [2.4, 1.2, -0.4, 1.2], [-0.4, 1.2, -0.4, -1.2]];
const goal = (x, y, r = 0.14) => `<geom name="goal" type="cylinder" pos="${x} ${y} 0.0012" size="${r} 0.001" rgba="0.1 0.62 0.44 1" contype="0" conaffinity="0"/>`;

/** The middle of the line to follow, as points. */
export const TRACK = Array.from({ length: 97 }, (_, i) => { const a = (i / 96) * 2 * Math.PI; return [0.72 * Math.sin(a) * (1 + 0.18 * Math.cos(2 * a)), 0.55 - 0.55 * Math.cos(a) + 0.1 * Math.sin(3 * a) * Math.sin(a)]; });
const line = TRACK.slice(1).map(([x, y], i) => { const [p, q] = TRACK[i]; return `<geom type="box" pos="${n((x + p) / 2)} ${n((y + q) / 2)} 0.0006" size="${n(Math.hypot(x - p, y - q) / 2 + 0.004)} 0.01 0.0005" euler="0 0 ${n((Math.atan2(y - q, x - p) * 180) / Math.PI)}" rgba="0.92 0.92 0.94 1" contype="0" conaffinity="0"/>`; }).join('');

/** Closed courses for robots that look at the floor: a black line of 2 cm on white, once with gentle bends and once with square corners. */
const rounded = (corners, r) => corners.flatMap((c, i) => {
  const [a, b] = [corners[(i + corners.length - 1) % corners.length], corners[(i + 1) % corners.length]];
  const to = (p) => { const d = Math.hypot(p[0] - c[0], p[1] - c[1]); return [c[0] + ((p[0] - c[0]) / d) * r, c[1] + ((p[1] - c[1]) / d) * r]; };
  return r ? [to(a), c.map((x, k) => (x * 2 + to(a)[k] + to(b)[k]) / 4), to(b)] : [c];
});
const SQUARE = rounded([[0.6, 0], [0.6, 0.45], [1.05, 0.45], [1.05, 1.0], [-0.45, 1.0], [-0.45, 0]], 0);
export const COURSES = { bends: TRACK, corners: [[0, 0], ...SQUARE, [0, 0]] };
export const RING = 0.55; // radius of a sumo ring: black, with a white edge of 4 cm
const paper = (x, y, a, b, colour) => `<geom type="box" pos="${x} ${y} 0.0002" size="${a} ${b} 0.0002" rgba="${colour}" contype="0" conaffinity="0"/>`;
const tape = (points) => points.slice(1).map(([x, y], i) => { const [p, q] = points[i]; return `<geom type="box" pos="${n((x + p) / 2)} ${n((y + q) / 2)} 0.0008" size="${n(Math.hypot(x - p, y - q) / 2 + 0.0098)} 0.01 0.0004" euler="0 0 ${n((Math.atan2(y - q, x - p) * 180) / Math.PI)}" rgba="0.03 0.03 0.03 1" contype="0" conaffinity="0"/>`; }).join('');

export const PLACES = {
  empty: { title: 'Empty floor', xml: FLOOR },
  room: { title: 'Room with boxes', xml: `${FLOOR}${ring.map((r, i) => wall(i, ...r)).join('')}${box('crate1', 1.25, 0, 0.07, 0.09, 0.16, 0.07, '0.55 0.38 0.2 1')}${box('crate2', 0.6, 0.75, 0.06, 0.1, 0.1, 0.06, '0.5 0.35 0.2 1')}${goal(2.05, 0)}` },
  wall: { title: 'Wall ahead', xml: `${FLOOR}${box('wall0', 1.3, 0, 0.08, 0.02, 0.7, 0.08, WALL)}` },
  maze: { title: 'Maze', xml: `${FLOOR}${[[-0.4, -0.9, 2.4, -0.9], [2.4, -0.9, 2.4, 1.2], [2.4, 1.2, -0.4, 1.2], [-0.4, 1.2, -0.4, -0.9], [0.4, -0.9, 0.4, 0.4], [1.0, 1.2, 1.0, -0.2], [1.65, -0.9, 1.65, 0.4]].map((r, i) => wall(i, ...r)).join('')}${goal(2.08, -0.6)}` },
  line: { title: 'Line on the floor', xml: `${FLOOR}${line}` },
  bends: { title: 'Black line with bends', xml: `${FLOOR}${paper(0, 0.55, 1.15, 0.85, '0.9 0.9 0.88 1')}${tape(COURSES.bends)}` },
  corners: { title: 'Black line with square corners', xml: `${FLOOR}${paper(0.3, 0.5, 1.0, 0.75, '0.9 0.9 0.88 1')}${tape(COURSES.corners)}` },
  ring: { title: 'Sumo ring', xml: `${FLOOR}<geom type="cylinder" pos="0 0 0.0003" size="${RING} 0.0003" rgba="0.93 0.93 0.92 1" contype="0" conaffinity="0"/><geom type="cylinder" pos="0 0 0.0007" size="${RING - 0.04} 0.0003" rgba="0.05 0.05 0.05 1" contype="0" conaffinity="0"/>${box('rival', 0.33, 0.12, 0.04, 0.05, 0.06, 0.04, '0.55 0.3 0.28 1')}` },
  ramp: { title: 'Ramp of 15 degrees', xml: `${FLOOR}<geom name="ramp" type="box" pos="1.18 0 0.0955" size="0.6 0.35 0.02" euler="0 -15 0" rgba="0.36 0.38 0.43 1" friction="1 0.01 0.001"/>` },
  table: { title: 'Table with cubes', xml: `${FLOOR}${goal(0.16, 0.18, 0.045)}
    ${[['red', 0.2, 0, '0.86 0.24 0.26 1'], ['blue', 0.22, -0.1, '0.2 0.52 0.9 1'], ['yellow', 0.15, -0.16, '0.92 0.7 0.08 1']].map(([name, x, y, c]) => `<body name="${name}" pos="${x} ${y} 0.0125"><freejoint/><geom name="${name}" type="box" size="0.0125 0.0125 0.0125" mass="0.015" rgba="${c}" friction="1.2 0.02 0.001" condim="4" solimp="0.95 0.99 0.001"/></body>`).join('')}` },
  hoops: { title: 'Hoops to fly through', xml: `${FLOOR}${[[0.8, 0, 0.6], [1.5, 0.5, 0.9], [0.8, 1.1, 0.7]].map(([x, y, z], h) => Array.from({ length: 16 }, (_, i) => { const a = (i / 16) * 2 * Math.PI; const r = 0.22; const turn = h === 1 ? 90 : 0; const across = r * Math.cos(a); return `<geom type="capsule" size="0.009 ${n(r * 0.19)}" pos="${n(x + (turn ? across : 0))} ${n(y + (turn ? 0 : across))} ${n(z + r * Math.sin(a))}" ${turn ? `euler="0 ${n((-a * 180) / Math.PI)} 0"` : `euler="${n((a * 180) / Math.PI)} 0 0"`} rgba="0.92 0.45 0.1 1"/>`; }).join('')).join('')}${goal(0, 1.1)}` },
  steps: { title: 'Low steps', xml: `${FLOOR}${[0, 1, 2].map((i) => box(`step${i}`, 1.2 + i * 0.45, 0, 0.012 * (i + 1), 0.225, 0.8, 0.012 * (i + 1), '0.36 0.38 0.43 1')).join('')}${goal(2.9, 0, 0.2)}` },
};

/** Puts a robot into a place. MuJoCo joins several worldbody sections by itself. */
export const together = (robot, place) => robot.replace(/<\/mujoco>\s*$/, `<worldbody>${PLACES[place].xml}</worldbody></mujoco>`);
