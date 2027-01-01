import { describe, expect, it } from 'vitest';
import * as p from './physics.js';

describe('motor and transmission', () => {
  it('balances electrical input against shaft work, copper loss and friction', () => {
    const idle = p.motor(6, 0);
    expect(idle.noLoad).toBeCloseTo(285);
    expect(idle.stall).toBeCloseTo(0.057);
    const stalled = p.motor(6, 0.08);
    expect(stalled.omega).toBe(0);
    expect(stalled.emf).toBeCloseTo(0);
    expect(stalled.heat).toBeCloseTo(18);
    const m = p.motor(6, 0.02);
    expect(m.emf).toBeCloseTo(m.omega * 0.02);
    expect(6 * m.current).toBeCloseTo(m.power + m.heat + 0.003 * m.omega);
    expect(p.motor(0, 0).efficiency).toBe(0);
  });
  it('stalls exactly at 27 mNm on 3 V', () => {
    expect(p.motor(3, 0.027).omega).toBe(0);
    expect(p.motor(3, 0.026999).omega).toBeGreaterThan(0);
  });
  it('finds the maximum efficiency inside the load range', () => {
    const { peak, peakLoad } = p.motor(8, 0);
    expect(p.motor(8, peakLoad).efficiency).toBeCloseTo(peak, 8);
    for (const d of [-0.001, 0.001]) expect(p.motor(8, peakLoad + d).efficiency).toBeLessThan(peak);
  });
  it('commutates six balanced pairs per electrical cycle', () => {
    const states = Array.from({ length: 6 }, (_, i) => p.commutate(((i + 0.5) * p.turn) / 12));
    expect(new Set(states).size).toBe(6);
    for (const s of states) expect([...s].sort()).toEqual([-1, 0, 1]);
    expect(p.commutate(Math.PI)).toEqual(states[0]);
  });
  it('preserves gear power apart from declared losses', () => {
    for (const planetary of [true, false]) {
      const m = p.gearTrain(12, 0.2, 12, 36, planetary);
      expect(m.speed).toBe(planetary ? 3 : -4);
      expect(Math.abs(m.speed * m.torque)).toBeCloseTo(12 * 0.2 * 0.92);
    }
    const screw = p.screw(2 * Math.PI, 0.1, 0.008);
    expect(screw.speed).toBeCloseTo(0.008);
    expect(screw.speed * screw.force).toBeCloseTo(0.35 * 0.1 * p.turn);
  });
  it('takes up backlash after a change of direction and reverses at the stroke limit', () => {
    const train = { omega: 5, ratio: 3, planetary: false, play: 0.02 };
    expect(p.gearAngles(train, 0.03).output).toBeCloseTo(0);
    expect(p.gearAngles(train, 4.03).output).toBeCloseTo(p.gearAngles(train, 4).output);
    expect(p.gearAngles(train, 4.09).output).toBeGreaterThan(p.gearAngles(train, 4).output);
    expect(p.screwPosition(0.01, 0.005, 2).angle).toBeCloseTo(-4 * p.turn);
    expect(p.screwPosition(0.01, 0.005, 3).distance).toBeCloseTo(0.01);
  });
  it('drops torque and loses synchronism at high step rates', () => {
    const slow = p.stepper(200, 0.21, 1),
      fast = p.stepper(1400, 0.21, 1);
    expect(slow.available).toBeGreaterThan(fast.available);
    expect(slow.omega).toBeCloseTo(p.turn);
    expect(fast.lost).toBe(true);
    expect(fast.omega).toBe(0);
    expect(p.servo(0.0015, 0).angle).toBeCloseTo(0);
    expect(p.servo(0.002, 0.15).error).toBeCloseTo(0.05);
  });
});

describe('joints', () => {
  it('projects gravity and clamps mechanical travel', () => {
    expect(p.hinge(0, 2, 0.15).torque).toBeCloseTo(0.3 * p.g);
    expect(p.hinge(2, 1, 0.1).angle).toBe(70 * p.rad);
    expect(p.slide(0.35, 2, Math.PI / 2)).toMatchObject({ force: 2 * p.g, position: 0.2, stopped: true });
  });
  it('round trips both inverse branches and the reach boundaries', () => {
    for (const a of [-2, 0, 1])
      for (const b of [-Math.PI, -1, 0, 1, Math.PI]) {
        const { x, y } = p.forward(a, b);
        const ik = p.inverse(x, y, 0.18, 0.12, b < 0 ? -1 : 1);
        const result = p.forward(ik.a, ik.b);
        expect(result.x).toBeCloseTo(x, 8);
        expect(result.y).toBeCloseTo(y, 8);
      }
    expect(p.inverse(0, 0)).toBeNull();
    expect(p.inverse(0.31, 0)).toBeNull();
  });
  it('removes steady gravity error and clamps wind-up on an impossible hold', () => {
    const gains = { kp: 6, ki: 5, kd: 0.45, mass: 0.6 };
    const full = p.joint(gains);
    expect(full.overshoot).toBeGreaterThan(0);
    expect(Math.abs(full.error)).toBeLessThan(0.001);
    expect(p.joint({ ...gains, ki: 0 }).error).toBeGreaterThan(0.05);
    const load = { ...gains, mass: 2 };
    expect(p.joint(load).trace.at(-1).integral).toBeGreaterThan(1);
    expect(p.joint({ ...load, protect: true }).trace.at(-1).integral).toBeLessThan(0.3);
  });
  it('samples at bounded, repeatable, nonuniform intervals', () => {
    const config = { kp: 6, ki: 5, kd: 0.45, mass: 0.6, period: 0.05 };
    const steady = p.joint(config),
      varying = p.joint({ ...config, jitter: 0.4 });
    expect(new Set(steady.intervals).size).toBe(1);
    expect(new Set(varying.intervals).size).toBeGreaterThan(1);
    expect(Math.min(...varying.intervals)).toBeGreaterThanOrEqual(0.03);
    expect(Math.max(...varying.intervals)).toBeLessThanOrEqual(0.071);
    expect(steady.error).not.toEqual(varying.error);
  });
});

describe('sensors', () => {
  it('decodes A/B forward, reverse, repeated readings and missing edges', () => {
    expect(p.decode([0, 2, 2, 3, 1, 0], 1).angle).toBeCloseTo(p.turn);
    expect(p.decode([0, 1, 3, 2, 0], 1).count).toBe(-4);
    expect(p.decode([0, 3, 1, 0], 1)).toMatchObject({ count: 2, invalid: 1 });
    expect(p.encoder(96, 24, 0).angle).toBeCloseTo(p.turn);
    expect(p.encoder(-96, 24, 5).invalid).toBeGreaterThan(0);
  });
  it('bounds gyro drift with noisy gravity measurements', () => {
    const end = p.imu(2 * p.rad, 6 * p.rad, 0.5).at(-1);
    expect((end.gyro - end.truth) / p.rad).toBeCloseTo(20, 0);
    expect(Math.abs(end.estimate - end.truth)).toBeLessThan(2 * p.rad);
    expect(p.complementary(1, 2, 0, 0.1, 0.1)).toBeCloseTo(0.6);
  });
  it('accounts for round trip and temperature', () => {
    const cold = p.echo(1, 0),
      warm = p.echo(1, 20);
    expect(cold.time).toBeCloseTo(2 / 331.3, 8);
    expect(warm.speed).toBeCloseTo(343.42);
    expect(warm.time).toBeLessThan(cold.time);
  });
  it('hits the nearest segment, including recesses and corners', () => {
    expect(p.castRay(0, 0, Math.PI / 2).distance).toBeCloseTo(0.65);
    expect(p.castRay(-1, 0, Math.PI / 2).distance).toBeCloseTo(1.45);
    expect(p.castRay(0, 0, Math.atan2(-1.45, 2)).distance).toBeCloseTo(Math.hypot(2, 1.45));
    expect(p.castRay(3, 0, 0)).toBeNull();
  });
  it('projects with inversion and clips at the sensor edge', () => {
    expect(p.camera(0.0032, 1, 1).field).toBeCloseTo(Math.PI / 2);
    expect(p.camera(0.004, 1, 1)).toMatchObject({ visible: false, image: -0.004 });
  });
});

describe('power', () => {
  it('reverses the bridge and detects simultaneous conduction', () => {
    expect(p.bridge(6, 0.5, -1, false)).toMatchObject({ average: -3, switches: [false, true, true, false] });
    expect(p.bridge(6, 0.5, 1, false, 0.6).switches).toEqual([false, true, false, true]);
    expect(p.bridge(6, 0.5, 1, true)).toMatchObject({ average: null, short: true });
    expect(p.bridge(6, 0, 1, true).short).toBe(false);
  });
  it('computes voltage sag and runtime in seconds from coulombs', () => {
    const m = p.battery(7.4, 0.1, 7200, 4, 3);
    expect(m.terminal).toBeCloseTo(7);
    expect(m.heat).toBeCloseTo(1.6);
    expect(m.limit).toBe(6);
    expect(m.runtime).toBe(1800);
  });
  it('uses the power difference for both kinds of regulator', () => {
    const m = p.regulator(12, 5, 2, 0.8);
    expect(m.linear).toBe(14);
    expect(m.buck).toBeCloseTo(2.5);
  });
});
