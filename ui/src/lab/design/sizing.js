import { casterMass, tyreMass } from '../robots/models';

/** Will it move, climb, last? Textbook sizing of a rover and an arm, in SI units. */
const G = 9.81;

/** Typical values for the kind of part, at the voltage they are rated for. Makers differ: the datasheet decides. */
export const MOTORS = {
  tt: { name: 'Yellow TT motor, 1:48', volts: 6, stall: 0.078, rpm: 200, stallAmps: 1.3, freeAmps: 0.16, mass: 0.03, price: 3 },
  n20: { name: 'N20 metal gear motor, 1:100', volts: 6, stall: 0.13, rpm: 220, stallAmps: 1.2, freeAmps: 0.07, mass: 0.01, price: 8 },
  jga25: { name: '25 mm gear motor, 1:34', volts: 12, stall: 0.45, rpm: 280, stallAmps: 2.2, freeAmps: 0.12, mass: 0.095, price: 16 },
  jgb37: { name: '37 mm gear motor, 1:50', volts: 12, stall: 1.6, rpm: 200, stallAmps: 5, freeAmps: 0.25, mass: 0.2, price: 25 },
};
export const BATTERIES = {
  aa4: { name: '4 AA cells (NiMH)', volts: 4.8, amps: 4, hours: 2, mass: 0.11, price: 12 },
  s2: { name: '2S lithium pack, 2200 mAh', volts: 7.4, amps: 20, hours: 2.2, mass: 0.13, price: 18 },
  s3: { name: '3S lithium pack, 2200 mAh', volts: 11.1, amps: 40, hours: 2.2, mass: 0.19, price: 25 },
  s3big: { name: '3S lithium pack, 5000 mAh', volts: 11.1, amps: 60, hours: 5, mass: 0.38, price: 45 },
};
export const DRIVERS = {
  l298: { name: 'L298N', amps: 2, peak: 3, drop: 1.8, price: 5 },
  tb6612: { name: 'TB6612FNG', amps: 1.2, peak: 3.2, drop: 0.3, price: 6 },
  drv8871: { name: 'DRV8871 (one per motor)', amps: 2.4, peak: 3.6, drop: 0.3, price: 8 },
  bts7960: { name: 'BTS7960 (one per motor)', amps: 15, peak: 40, drop: 0.2, price: 10 },
};
export const SERVOS = {
  sg90: { name: 'SG90', torque: 0.18, mass: 0.009, price: 3 },
  mg996r: { name: 'MG996R', torque: 0.92, mass: 0.055, price: 7 },
  ds3218: { name: 'DS3218', torque: 1.9, mass: 0.06, price: 13 },
  sts7: { name: 'STS3215 at 7.4 V', torque: 1.9, mass: 0.055, price: 14 },
  sts12: { name: 'STS3215 at 12 V', torque: 2.9, mass: 0.055, price: 16 },
};

export const START = { motor: 'tt', battery: 's2', driver: 'tb6612', driven: 2, wheel: 0.033, length: 0.2, width: 0.13, frame: 0.25, load: 0, slope: 10, grip: 0.8 };

export function sizeRover(o) {
  const motor = MOTORS[o.motor];
  const battery = BATTERIES[o.battery];
  const driver = DRIVERS[o.driver];
  const volts = battery.volts - driver.drop; // what is left for the motor
  const scale = volts / motor.volts; // a brushed motor's stall torque and top speed grow with voltage
  const stall = motor.stall * scale;
  const free = ((motor.rpm * 2 * Math.PI) / 60) * scale;
  const mass = o.frame + battery.mass + motor.mass * o.driven + 0.06 + tyreMass * o.driven + (o.driven === 4 ? 0 : casterMass) + o.load;
  const roll = 0.03; // rolling resistance of small rubber wheels
  const need = (angle) => (mass * G * (Math.sin(angle) + roll * Math.cos(angle)) * o.wheel) / o.driven;
  const at = (angle) => { const t = need(angle); return { torque: t, speed: Math.max(0, free * (1 - t / stall)) * o.wheel, amps: motor.freeAmps + (motor.stallAmps * scale - motor.freeAmps) * Math.min(1, t / stall) }; };
  const flat = at(0);
  const hill = at((o.slope * Math.PI) / 180);
  const carried = o.driven === 4 ? 1 : 0.7; // share of the weight on driven wheels
  const byGrip = Math.atan(Math.max(0, o.grip * carried - roll)) * (180 / Math.PI);
  hill.slips = o.slope > byGrip;
  if (hill.slips) hill.speed = 0;
  const ratio = (stall * o.driven) / (mass * G * o.wheel);
  const byTorque = ratio >= 1 ? 90 : Math.max(0, Math.asin(ratio) * (180 / Math.PI) - 1.7);
  const each = /one per motor/.test(driver.name) ? 1 : o.driven / 2; // motors on one channel of the driver
  const drain = flat.amps * o.driven + 0.25; // controller and sensors take about a quarter ampere
  const push = Math.min(stall * o.driven / o.wheel, o.grip * carried * mass * G);
  const result = { volts, stall, free, mass, flat, hill, climbs: Math.min(byGrip, byTorque), limit: byGrip < byTorque ? 'grip' : 'torque', minutes: ((battery.hours * 0.8) / drain) * 60, acceleration: Math.max(0, push / mass - roll * G), jam: motor.stallAmps * scale * o.driven, price: motor.price * o.driven + battery.price + driver.price * (/one per motor/.test(driver.name) ? o.driven : 1) + 25 };
  const notes = [];
  const say = (kind, title, why) => notes.push({ kind, title, why });
  if (volts > motor.volts * 1.35) say('bad', 'Too much voltage for this motor', `It gets ${volts.toFixed(1)} V and is made for ${motor.volts} V. It runs faster but wears out and overheats. Use a smaller battery, or limit the PWM to ${Math.round((motor.volts / volts) * 100)} %.`);
  if (volts < motor.volts * 0.6) say('warn', 'Weak and slow', `The motor is made for ${motor.volts} V and gets ${volts.toFixed(1)} V, so it has only ${Math.round(scale * 100)} % of its torque and speed.`);
  if (hill.torque >= stall) say('bad', `It cannot climb ${o.slope}°`, `Each motor would need ${(hill.torque * 1000).toFixed(0)} mNm and stops at ${(stall * 1000).toFixed(0)} mNm. Use smaller wheels, more gear reduction or less weight.`);
  else if (hill.torque > stall * 0.3) say('warn', 'The motors will get hot uphill', `They need ${Math.round((hill.torque / stall) * 100)} % of their stall torque. Up to about 30 % is fine for long, above that only for seconds.`);
  if (o.slope > byGrip) say('bad', 'The wheels slip before that', `With this grip and ${o.driven} driven wheels it holds up to ${byGrip.toFixed(0)}°. Softer tyres or four driven wheels help, stronger motors do not.`);
  if (motor.stallAmps * scale * each > driver.peak) say('bad', 'A blocked wheel destroys the driver', `Stalled, ${each > 1 ? 'the two motors on one channel take' : 'one motor takes'} ${(motor.stallAmps * scale * each).toFixed(1)} A and the ${driver.name} stands ${driver.peak} A for a moment. Choose a bigger driver or one that limits the current.`);
  else if (hill.amps * each > driver.amps) say('warn', 'The driver works at its limit', `${(hill.amps * each).toFixed(1)} A per channel uphill, and it is made for ${driver.amps} A.`);
  if (result.jam > battery.amps) say('bad', 'The battery cannot deliver that', `If all wheels block, the motors ask for ${result.jam.toFixed(1)} A. The battery gives ${battery.amps} A, its voltage collapses and the controller restarts.`);
  if (driver.drop > 1 && battery.volts < 8) say('warn', 'The driver eats your voltage', `The L298N loses about ${driver.drop} V as heat: ${Math.round((driver.drop / battery.volts) * 100)} % of the battery. A TB6612FNG or DRV8871 loses almost nothing.`);
  if (o.wheel * 2 > o.length) say('warn', 'Wheels longer than the body', 'It can tip over backwards when it starts. Make the body longer or put the battery in front.');
  if (!notes.length) say('good', 'This fits together', 'Enough torque, grip and current, with a reserve.');
  return { ...result, notes, model: { length: o.length, width: o.width, wheel: o.wheel, driven: o.driven, bodyMass: o.frame + motor.mass * o.driven + 0.06, batteryMass: battery.mass, load: o.load, volts: Number(volts.toFixed(2)), motor: { stall, speed: free }, grip: o.grip } };
}

export const ARM_START = { upper: 0.12, fore: 0.12, hand: 0.08, payload: 0.1, servo: 'mg996r', beam: 0.15 };
/** Static torque with the arm stretched out level, the worst pose there is. */
export function sizeArm(o) {
  const servo = SERVOS[o.servo];
  const beam = (l) => l * o.beam; // kg per metre of printed part
  // Masses with their distance from the shoulder: links in their middle, servos at the joints, payload at the tip.
  const reach = o.upper + o.fore + o.hand;
  const things = [[beam(o.upper), o.upper / 2], [servo.mass, o.upper], [beam(o.fore), o.upper + o.fore / 2], [servo.mass, o.upper + o.fore], [beam(o.hand) + servo.mass, o.upper + o.fore + o.hand / 2], [o.payload, reach]];
  const around = (x) => things.reduce((sum, [m, d]) => sum + (d > x + 1e-9 ? m * G * (d - x) : 0), 0);
  const joints = [['Shoulder', 0], ['Elbow', o.upper], ['Wrist', o.upper + o.fore]].map(([name, x]) => { const torque = around(x); return { name, torque, share: torque / servo.torque }; });
  const most = Math.max(0, (servo.torque / 2 - (joints[0].torque - o.payload * G * reach)) / (G * reach));
  const notes = joints.filter((j) => j.share > 0.5).map((j) => ({ kind: j.share >= 1 ? 'bad' : 'warn', title: j.share >= 1 ? `The ${j.name.toLowerCase()} falls down` : `Little reserve in the ${j.name.toLowerCase()}`, why: `It needs ${j.torque.toFixed(2)} Nm to hold still, stretched out. The servo stalls at ${servo.torque} Nm. Plan for half of that, because moving takes extra and servos overheat near stall.` }));
  if (!notes.length) notes.push({ kind: 'good', title: 'All joints have at least a double reserve', why: 'It can hold, move and speed up in every pose.' });
  return { joints, reach, payload: most, notes, price: servo.price * 5 };
}

export function armModel(o) {
  const servo = SERVOS[o.servo];
  const link = (l, next, name, colour) => `<body name="${name}" pos="${next} 0 0"><joint name="${name}" axis="0 -1 0" range="-2.4 2.4" damping="0.02" armature="0.002"/><geom type="capsule" fromto="0 0 0 ${l} 0 0" size="0.011" mass="${(l * o.beam).toFixed(4)}" rgba="${colour}"/><geom type="box" size="0.014 0.012 0.02" mass="${servo.mass}" rgba="0.14 0.14 0.16 1"/>${name === 'wrist' ? `<geom type="box" size="0.012 0.014 0.012" mass="${servo.mass}" pos="${l / 2} 0 0" rgba="0.14 0.14 0.16 1"/>` : ''}`;
  return `<mujoco model="your arm"><compiler angle="radian"/><option timestep="0.002" integrator="implicitfast"/><default><geom contype="0" conaffinity="0"/></default><worldbody><geom type="cylinder" size="0.05 0.045" pos="0 0 0.045" rgba="0.3 0.31 0.35 1"/><body name="base" pos="0 0 0.1"><joint name="base" axis="0 0 1" range="-2.6 2.6" damping="0.02" armature="0.002"/><geom type="cylinder" size="0.03 0.012" mass="0.08" rgba="0.87 0.36 0.09 1"/>${link(o.upper, 0, 'shoulder', '0.87 0.36 0.09 1')}${link(o.fore, o.upper, 'elbow', '0.85 0.85 0.88 1')}${link(o.hand, o.fore, 'wrist', '0.87 0.36 0.09 1')}<geom name="payload" type="box" size="0.015 0.015 0.015" pos="${o.hand} 0 0" mass="${Math.max(0.001, o.payload)}" rgba="0.2 0.52 0.9 1"/></body></body></body></body></worldbody><actuator>${['base', 'shoulder', 'elbow', 'wrist'].map((j) => `<position name="${j}" joint="${j}" kp="${(servo.torque * 12).toFixed(2)}" kv="${(servo.torque * 0.5).toFixed(3)}" forcerange="-${servo.torque} ${servo.torque}" ctrlrange="-2.4 2.4"/>`).join('')}</actuator></mujoco>`;
}
